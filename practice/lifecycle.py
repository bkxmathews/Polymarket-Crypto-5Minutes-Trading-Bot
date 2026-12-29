"""Lifecycle of the sole worker. No code here can reset a C1 marker."""

from contextlib import contextmanager
import os
from pathlib import Path
import secrets
import signal
import socket
import sqlite3
import time

from . import custody
from .readiness import LISTENER_LIMIT, Channel, ProtocolError, now, require

current = None
RECEIPT = "s3.exit"


class Cancelled(Exception):
    """Only raised at a reversible boundary, never wrapped around COMMIT."""


def inherited():
    return (current.lease,) if current else ()


def note(event, **fields):
    if current:
        current.journal.note(event, **fields)


def bootstrap(pending):
    global current
    root = Path.home() / ".poly-practice"
    root.mkdir(0o700, parents=True, exist_ok=True)
    current = Worker(root)
    signal.signal(signal.SIGINT, current.stop)
    signal.signal(signal.SIGTERM, current.stop)
    if pending():
        current.stop(pending(), None)
    current.stage("HANDLERS_READY")


def step(state):
    if current:
        current.stage(state)


def check():
    if current:
        current.check()


@contextmanager
def admission():
    if not current:
        yield
        return
    with custody.serialize(current.root):
        # Linearization: final cancellation/parent check under the same
        # interlock as 'stop'. No slow preparation inside the interlock.
        current.check()
        yield


class Worker:
    def __init__(self, root):
        self.root = root
        self.reason = None
        self.phase = "SPAWNED"
        self.parent = os.getppid()
        self.permit = False
        self.permit_until = None
        self.repair = None
        self.sequence = 0
        self.channel = None
        self.cleared = False
        self.store_touched = False
        raw = os.environ.pop("PRACTICE_STARTUP", None)
        if raw is None:
            require("PRACTICE_EXIT_PIPE" not in os.environ)
            self.manual = custody.acquire(root / custody.FAMILY)
            self.lease = self.manual.fileno()
            self.identity = [1, secrets.token_hex(16), 1, os.getpid()]
        else:
            instance, attempt, parent, lease, ipc, started = raw.split(".")
            require(self.parent == int(parent) and int(ipc) > 2)
            self.lease = int(lease)
            custody.verify_lease(root, self.lease)
            self.channel = Channel(
                socket.socket(fileno=int(ipc)),
                instance,
                int(attempt),
                os.getpid(),
                int(started) / 1e6,
            )
            self.identity = self.channel.identity
        self.journal = custody.Journal(
            root, "worker", self.identity[1], self.identity[2]
        )

    def stop(self, sig, _frame):
        # No locks, logging, exceptions or I/O in a signal handler.
        self.reason = self.reason or ("SIGINT" if sig == signal.SIGINT else "SIGTERM")

    def revoked(self):
        # Also usable by the new threads, without ever consuming the main
        # thread's control messages.
        return (
            self.reason is not None
            or (
                self.permit_until is not None
                and self.phase != "ACCEPTING"
                and now() >= self.permit_until
            )
            or (self.root / "disabled").exists()
            or (self.channel is not None and os.getppid() != self.parent)
        )

    def draining(self):
        # Direct TERM/INT must transfer control to S1, including a long final full.
        if self.channel and self.reason in ("SIGTERM", "SIGINT", "DISABLED", "IP_GONE"):
            try:
                self.channel.send("DRAIN")
            except ProtocolError as exc:
                self.journal.note("DRAIN_CHANNEL_LOST", exc=exc)

    def poll(self):
        if self.reason:
            return True
        if (self.root / "disabled").exists():
            self.reason = "DISABLED"
        elif self.channel:
            if os.getppid() != self.parent:
                self.reason = "PARENT_LOST"
            else:
                try:
                    for kind, number, value in self.channel.read():
                        if kind == "PERMIT":
                            require(
                                self.phase == "ENGINE_ARMED"
                                and not self.permit
                                and now() < number / 1e6 <= now() + LISTENER_LIMIT
                                and not value
                            )
                            self.permit = True
                            self.permit_until = number / 1e6
                        elif kind == "REPAIR":
                            require(self.phase == "ACCEPTING" and number and not value)
                            self.repair = (number, self.channel.last)
                        elif kind == "CANCEL":
                            require(not number and not value)
                            self.reason = "PARENT_STOP"
                            break
                        else:
                            raise ProtocolError()
                except (EOFError, OSError, ProtocolError) as exc:
                    self.reason = (
                        "PARENT_LOST" if isinstance(exc, EOFError) else "IPC_FAILURE"
                    )
                    self.journal.note("CHANNEL_LOST", exc=exc, state=self.phase)
        return bool(self.reason)

    def check(self):
        if (
            self.permit_until
            and self.phase != "ACCEPTING"
            and now() >= self.permit_until
        ):
            self.reason = "PERMIT_EXPIRED"
        if self.poll():
            raise Cancelled()

    def send(self, kind, number=0, value=0):
        if self.channel:
            try:
                self.channel.send(kind, number, value)
            except ProtocolError as exc:
                self.journal.note("CHANNEL_FAILED", exc=exc, state=self.phase)
                self.reason = "IPC_FAILURE"
                raise Cancelled() from exc

    def stage(self, state):
        self.check()
        self.phase = state
        self.send(state)
        self.journal.note(
            "STAGE", state=state, vm_callbacks=getattr(self, "vm_steps", 0)
        )
        if state == "ENGINE_ARMED" and self.channel:
            until = now() + 5
            while not self.permit:
                self.check()
                if now() >= until:
                    raise TimeoutError("permit")
                if not self.permit:
                    time.sleep(0.02)

    def cycle(self, pulse):
        count, stamp = pulse.completed()
        if count > self.sequence:
            self.send("CYCLE", count, int(stamp * 1e6))
            self.sequence = count

    def repair_for(self, generation):
        request, self.repair = self.repair, None
        if request and request[0] == generation and now() - request[1] <= 5:
            self.request_until = request[1] + 5
            return True
        return False

    def finish(self, result):
        require(
            result == "VERIFIED"
            or (result == "BEFORE_STORE" and not self.store_touched)
        )
        self.journal.note(
            "STOPPED", result=result, reason=self.reason, state=self.phase
        )
        if self.channel:
            custody.publish(
                self.root,
                RECEIPT,
                dict(identity=self.identity, result=result, reason=self.reason),
                durable=False,
            )
            self.channel.close()
        self.cleared = True


@contextmanager
def interruptible_checks(db):
    """Installed only during the read-only validation part of startup recovery."""
    if current is None:
        yield
        return
    worker = current
    interrupted = False
    ticks = 0

    def progress():
        nonlocal ticks, interrupted
        ticks += 1
        interrupted = worker.reason is not None
        return int(interrupted)

    db.set_progress_handler(progress, 100000)
    try:
        yield
    except sqlite3.OperationalError as exc:
        if (
            interrupted
            and getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_INTERRUPT
        ):
            raise Cancelled() from exc
        raise
    finally:
        db.set_progress_handler(None, 0)
        worker.vm_steps = ticks
    worker.check()
