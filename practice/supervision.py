"""S3. Supervise evidence of progress even when the listener or IP is missing."""

import http.client
import os
import signal
import ssl
import time

from . import custody, health
from .readiness import Attempt, Expired, ProtocolError, now, proof

BOOTSTRAP = 15
WAIT_IP = 90


def problem(exc):
    if isinstance(exc, ssl.SSLCertVerificationError):
        return "CERTIFICATE"
    if isinstance(exc, ssl.SSLError):
        return "TLS"
    if isinstance(exc, TimeoutError):
        return "TIMEOUT"
    if isinstance(exc, ConnectionRefusedError):
        return "REFUSED"
    if isinstance(exc, ConnectionError) and exc.errno in (401, 403):
        return "AUTH"
    if isinstance(exc, (OSError, http.client.HTTPException)):
        return "LINK"
    return "IDENTITY"


class Draining(Exception):
    pass


class Status:
    """Publications for local CLI correlation, not authority for the worker."""

    def __init__(self, root, journal):
        self.root = root
        self.journal = journal
        self.pid = os.getpid()
        self.last = {}

    def publish(
        self, phase, pid=0, generation=0, reason="", *, verified=None, **fields
    ):
        data = dict(
            instance=self.journal.instance,
            supervisor=self.pid,
            attempt=self.journal.attempt,
            pid=pid,
            phase=phase,
            generation=generation,
            reason=reason,
            **fields,
        )
        if data != self.last:
            self.journal.note(
                "SUPERVISION",
                worker=pid,
                phase=phase,
                generation=generation,
                reason=reason,
                **fields,
            )
            self.last = data
        # Keep fresh, private cycle evidence for CLI correlation without
        # adding one forensic journal entry per ordinary cycle.
        custody.publish(
            self.root,
            custody.STATE,
            dict(data, at=int(now() * 1e6), verified=verified),
            durable=False,
        )


class Monitor:
    """Own one Popen, one control socket and one non-renewable startup clock."""

    def __init__(
        self, child, channel, start, timeout, probe, status, circuit, log, signals=None
    ):
        self.signals = signals
        self.child, self.wire, self.probe = child, channel, probe
        self.status, self.circuit, self.log = status, circuit, log
        self.note = status.journal.note
        self.watch = Attempt(start, timeout)
        self.previous = self.problem = ""
        self.link_errors = 0
        self.due = start
        self.offline = self.degraded = self.no_link = None
        self.lagged = False
        self.stamped = self.last_proof = None
        self.stage()

    def stage(self):
        w = self.watch
        self.status.publish(
            w.state,
            self.child.pid,
            w.generation,
            deadline=int(w.deadline * 1e6),
            absolute=int(w.end * 1e6),
        )

    def traffic(self, stopping):
        w = self.watch
        if self.signals is not None:
            try:
                data = os.read(self.signals, 64)
            except BlockingIOError:
                data = b""
            if signal.SIGTERM in data or signal.SIGINT in data:
                self.note("DIRECT_SIGNAL", state=w.state)
                raise Draining()
        for message in self.wire.read():
            clock = now()
            kind = message[0]
            if message == ("DRAIN", 0, 0):
                raise Draining()
            w.step(message, clock)
            if kind == "CYCLE":
                if self.stamped is None:
                    self.note("FIRST_CYCLE", cycles=w.cycles, completed_us=message[2])
                    self.stamped = clock
                    self.due = clock
                continue
            if kind == "VM":
                self.note(
                    "PREFLIGHT_PROGRESS",
                    vm_callbacks=w.progress,
                    remaining_ms=round(1000 * (w.deadline - clock)),
                )
                continue
            if kind == "LISTENER":
                self.link_errors = 0
                self.previous = ""
                self.status.publish("REVERIFY", self.child.pid, w.generation)
                self.due = clock
            else:
                self.stage()
            if kind == "ENGINE_ARMED" and not stopping():
                w.grant(now())
                self.wire.send("PERMIT", int(w.deadline * 1e6))
                self.note("PERMIT", worker=self.child.pid)

    def outcome(self, action, cause="", result=None):
        w = self.watch
        if self.previous != action or self.problem != cause:
            extra = (
                ""
                if result is None
                else (
                    f" mode={result['mode']} ms={result['ms']} cycles={result['cycles']}"
                )
            )
            self.log(
                f"WATCH_{action} pid={self.child.pid} generation={w.generation} reason={cause or '-'}"
                + extra
            )
        self.previous, self.problem = action, cause
        if action != "OK":
            self.status.publish(
                action,
                self.child.pid,
                w.generation,
                cause,
                deadline=None if w.ready else int(w.deadline * 1e6),
            )

    def deadlines(self, clock):
        w = self.watch
        w.check(clock)
        if not w.ready:
            if clock - w.last >= 2 * health.CHECK and not self.lagged:
                self.lagged = True
                self.note(
                    "SLOW",
                    state=w.state,
                    remaining_ms=round(1000 * (w.deadline - clock)),
                )
            return
        # No reset by a good socket, an IP flap, a synthetic timer or a jump of UTC.
        if clock - w.cycle_time >= health.STALL:
            if self.previous != "STALLED":
                self.outcome("STALLED", "NO_CYCLE")
            if clock - w.cycle_time >= health.STALL + 2 * health.CHECK:
                return "NO_CYCLE"
            # Give the engine its two final checks. An overlapping IP loss
            # must not relabel a real stall as a graceful network shutdown.
            return None
        if self.last_proof is not None and clock - self.last_proof >= health.STALL:
            return "NETWORK" if self.offline is not None else "NO_PROOF"
        if self.no_link is not None and clock - self.no_link >= health.STALL:
            return "NETWORK" if self.offline is not None else "NO_PROOF"
        if self.degraded is not None and clock - self.degraded >= health.STALL:
            return "NO_PROOF"

    def observe(self, stopping):
        w = self.watch
        clock = now()
        self.due = clock + health.CHECK
        available = health.local_ip(self.probe.address)
        w.link(available, clock)
        if not available:
            if self.no_link is None:
                self.no_link = clock
            self.offline = clock
            self.outcome("OFFLINE", "IP")
            return
        if self.offline is not None:
            self.offline = None
            self.outcome("RESUME")
        try:
            report = self.probe.check()
            cause = proof(report, self.wire.identity, w.generation, health.STALL)
        except Exception as exc:
            cause = problem(exc)
            self.note("PROBE_FAILURE", exc=exc, cause=cause, generation=w.generation)
            report = None
        if stopping() or self.child.poll() is not None:
            return
        # Recheck absolute deadlines after a slow probe. A private notification
        # may already have revoked this listener while HTTPS was in flight.
        generation = w.generation
        self.traffic(stopping)
        clock = now()
        w.check(clock)
        if generation != w.generation or stopping():
            return
        if self.degraded is None:
            self.degraded = clock
        if cause in ("TIMEOUT", "LINK", "REFUSED"):
            self.link_errors += 1
            if self.link_errors >= 2 * health.FAILURES:
                return "UNRESPONSIVE"
            if self.link_errors == health.FAILURES:
                self.wire.send("REPAIR", w.generation)
                self.outcome("REBIND", cause)
            else:
                self.outcome("FAILED", cause)
            return
        self.link_errors = 0
        # A first cycle can process several batches of provider timeouts.
        # Require real, authenticated local capabilities first. Never extend
        # on a mismatched claim, cycle number or subsequent status report.
        if (
            cause == "ENGINE"
            and not w.first_cycle_pending
            and not w.ready
            and not w.cycles
            and not report["cycles"]
            and not report["completed_us"]
            and report.get("cycle_mode") == "STARTING"
            and report["beats"]["engine"].get("state") == "STARTING"
            and report.get("engine_alive") is True
        ):
            w.awaiting_cycle(clock)
            self.note(
                "AUTHENTICATED",
                generation=generation,
                engine_deadline=int(w.deadline * 1e6),
            )
        if cause != "OK":
            if cause == "ENGINE" and not w.ready and w.first_cycle_pending:
                self.outcome("WAIT_ENGINE", cause)
            else:
                self.outcome(cause, cause)
            if (
                not w.ready
                and not w.first_cycle_pending
                and (
                    cause == "ENGINE"
                    or (
                        cause in ("AUTH", "STORAGE", "C1")
                        and w.deadline - clock <= 2 * health.CHECK
                    )
                )
            ):
                self.due = clock + min(1, health.CHECK)
            return
        if (
            not w.cycles
            or clock - w.cycle_time >= health.STALL
            or report["cycles"] != w.cycles
            or report["completed_us"] != w.cycle_us
        ):
            # Crossed a cycle boundary. Challenge afresh instead of mixing proofs.
            self.due = clock + 0.25
            self.outcome("PENDING", "CYCLE")
            return
        if not w.ready:
            self.circuit.confirmed()
            w.check(now())
            w.ready = True
            self.note(
                "READY",
                mode=report["mode"],
                generation=generation,
                cycles=w.cycles,
                elapsed_ms=round(1000 * (clock - w.start)),
            )
        self.no_link = self.degraded = None
        self.last_proof = clock
        self.outcome("OK", result=report)
        self.status.publish(
            "READY_" + report["mode"],
            self.child.pid,
            generation,
            verified=[w.cycles, w.cycle_us],
        )

    def run(self, stopping):
        skew = now() - time.monotonic()
        while self.child.poll() is None and not stopping():
            try:
                delta = now() - time.monotonic()
                if abs(delta - skew) > 1:
                    self.note("SUSPEND_GAP", delta_ms=round(1000 * (delta - skew)))
                    self.due = now()
                    skew = delta
                self.traffic(stopping)
                why = self.deadlines(now())
                if why:
                    return why
                if self.watch.generation and now() >= self.due and not stopping():
                    why = self.observe(stopping)
                    if why:
                        return why
            except Draining:
                return "DRAIN"
            except EOFError:
                # Normal FIN follows the receipt. Give a returning interpreter
                # a bounded chance to exit before classifying the broken channel.
                return "EOF"
            except Expired:
                self.note(
                    "EXPIRED",
                    state=self.watch.state,
                    cause=self.problem,
                    elapsed_ms=round(1000 * (now() - self.watch.start)),
                )
                if self.offline is not None and self.watch.generation:
                    return "NETWORK"
                return "DEADLINE_" + self.watch.state
            except (ProtocolError, OSError) as exc:
                self.note("IPC_FAILURE", state=self.watch.state, exc=exc)
                return "IPC_FAILURE"
            time.sleep(0.05)
        return "STOP" if stopping() else "EXIT"
