"""S3. Single-use, full-duplex worker channel and monotonic startup contract.

No SQL, network endpoint, clock-of-day decision or deserialization of objects.
One sender on each side (the main threads). A frame is never retried after
a short write. Losing the channel revokes this attempt.
"""

import json
import math
import time

FRAME = 512
BATCH = 12
LAG = 5
LISTENER_LIMIT = 10  # 5 s bind retry, interlock + listener/thread dispatch
AUTH_LIMIT = 17  # 3 polling intervals + one complete HTTPS challenge
JOIN_LIMIT = 7  # after a timely first cycle, one interval plus one challenge
ENGINE_STALL = 90  # also the operating watchdog's maximum age of a completed cycle
BOOT_CLOCK = getattr(time, "CLOCK_BOOTTIME", None)
if BOOT_CLOCK is not None:
    try:
        time.clock_gettime_ns(BOOT_CLOCK)
    except (OSError, ValueError):
        BOOT_CLOCK = None


def now():
    """Monotonic including suspend if available. Never infer elapsed time from UTC."""
    if BOOT_CLOCK is not None:
        return time.clock_gettime_ns(BOOT_CLOCK) / 1e9
    return time.monotonic()


class ProtocolError(Exception):
    pass


class Expired(TimeoutError):
    pass


def require(ok):
    if not ok:
        raise ProtocolError()


def integer(value, low=0, high=2**63 - 1):
    return type(value) is int and low <= value <= high


def identifier(value):
    return (
        type(value) is str
        and len(value) == 32
        and all(c in "0123456789abcdef" for c in value)
    )


class Channel:
    """Identity is established by inherited FDs plus the direct child's Popen.

    An instance ID is a correlation value, not an authorization secret. The
    attempt counter is local to one supervisor. No shared inbox or replay file.
    """

    def __init__(self, sock, instance, attempt, pid, start):
        require(identifier(instance) and integer(attempt, 1) and integer(pid, 1))
        self.identity = [1, instance, attempt, pid]
        self.sock = sock
        sock.setblocking(False)
        sock.set_inheritable(False)
        self.sent = self.received = 0
        self.last = start
        self.buffer = bytearray()

    def close(self):
        self.sock.close()

    def send(self, kind, number=0, value=0):
        data = self.identity + [self.sent + 1, int(now() * 1e6), kind, number, value]
        frame = (
            json.dumps(data, ensure_ascii=True, separators=(",", ":")).encode() + b"\n"
        )
        require(len(frame) <= FRAME)
        try:
            size = self.sock.send(frame)
        except OSError as exc:
            raise ProtocolError() from exc
        require(size == len(frame))
        self.sent += 1

    def _parse(self, line, clock):
        require(0 < len(line) < FRAME)
        try:
            msg = json.loads(line.decode("ascii"))
        except (ValueError, RecursionError) as exc:
            raise ProtocolError() from exc
        require(type(msg) is list and len(msg) == 9 and msg[:4] == self.identity)
        require(all(integer(msg[i]) for i in (0, 2, 3, 4, 5, 7, 8)))
        seq, stamp, kind, number, value = msg[4:]
        require(seq == self.received + 1 and type(kind) is str and 1 <= len(kind) <= 32)
        # The parent passed the original spawn instant to the child.
        require(
            int(self.last * 1e6) <= stamp <= int(clock * 1e6)
            and clock - stamp / 1e6 <= LAG
        )
        self.last = stamp / 1e6
        self.received = seq
        return kind, number, value

    def read(self):
        """One bounded read. A flood is a protocol failure, never a busy loop."""
        try:
            data = self.sock.recv(BATCH * FRAME)
        except BlockingIOError:
            return []
        if not data:
            raise EOFError()
        self.buffer.extend(data)
        lines = self.buffer.split(b"\n")
        self.buffer = lines.pop()
        require(len(self.buffer) < FRAME and len(lines) <= BATCH)
        clock = now()
        return [self._parse(line, clock) for line in lines]


# Only real boundaries. Repeated progress never changes the relative or absolute
# deadline. Group small related states into a common (non-renewable) budget.
STATES = (
    "SPAWNED",
    "HANDLERS_READY",
    "WORKER_LOCKED",
    "PREFLIGHT",
    "ACCESS_CHECK",
    "STORE_OPEN",
    "C1_BOUND",
    "RECONCILING",
    "ENGINE_ARMED",
    "LISTENER_BOUND",
    "ACCEPTING",
)
MODES = ("KILL", "STOP", "PAUSE", "RUN")
PHASE = {
    "SPAWNED": "IMPORT",
    "HANDLERS_READY": "IMPORT",
    "WORKER_LOCKED": "IMPORT",
    "PREFLIGHT": "PREFLIGHT",
    "ACCESS_CHECK": "ACCESS",
    "STORE_OPEN": "STORE",
    "C1_BOUND": "STORE",
    "RECONCILING": "RECOVERY",
    "ENGINE_ARMED": "LISTENER",
    "LISTENER_BOUND": "LISTENER",
    "ACCEPTING": "AUTH",
}


def ceiling(timeout):
    # 10 imports + (T+3) inspection + 15 access + 10 store + (T+10)
    # reconciliation. First-cycle and IP/auth clocks overlap after ACCEPTING.
    return 2 * timeout + 48 + LISTENER_LIMIT + ENGINE_STALL + JOIN_LIMIT


class Attempt:
    """Parent-owned state. Worker timestamps can only tighten, never extend."""

    def __init__(self, start, timeout):
        require(integer(timeout, 5, 300))
        self.budgets = dict(
            IMPORT=10,
            PREFLIGHT=timeout + 3,
            ACCESS=15,
            STORE=10,
            RECOVERY=timeout + 10,
            LISTENER=LISTENER_LIMIT,
            AUTH=AUTH_LIMIT,
        )
        self.start = start
        self.end = start + ceiling(timeout)
        self.deadline = start + self.budgets["IMPORT"]
        self.state = "SPAWNED"
        self.progress = self.generation = self.cycles = 0
        self.cycle_time = self.accepted = self.remaining_auth = None
        self.permitted = self.ready = self.first_cycle_pending = False
        self.last = start
        self.granted_us = None

    def check(self, clock):
        if not self.ready and clock >= self.deadline:
            raise Expired(self.state)

    def link(self, available, clock):
        """Count only observable IP outages, never TLS/auth failures, as offline.

        The parent measures this itself. Even a flapping IP cannot move the
        fixed cap, defer import/inspection or forgive a stalled engine.
        """
        if self.ready or self.first_cycle_pending:
            return
        self.check(clock)
        require(self.state == "ACCEPTING")
        cap = min(self.end, self.accepted + ENGINE_STALL)
        if not available and self.remaining_auth is None:
            self.remaining_auth = self.deadline - clock
            self.deadline = cap
        elif available and self.remaining_auth is not None:
            self.deadline = min(cap, clock + self.remaining_auth)
            self.remaining_auth = None

    def step(self, message, clock):
        self.check(clock)
        kind, number, value = message
        if kind == "VM":
            require(self.state == "PREFLIGHT" and number > self.progress and not value)
            self.progress = number
        elif kind == "CYCLE":
            require(self.state == "ACCEPTING" and number > self.cycles)
            require(
                self.granted_us is not None
                and self.granted_us <= value <= int(clock * 1e6)
                and number <= 1 + (value - self.granted_us) // 100000
            )
            stamp = value / 1e6
            require(
                self.start - 1e-6 <= stamp <= clock
                and (self.cycle_time is None or stamp > self.cycle_time)
            )
            if self.first_cycle_pending and not self.cycles:
                # The private proof was timely. Allow a bounded last
                # cross-check, without forgiving a late cycle on either side.
                self.deadline = min(self.end, max(self.deadline, clock + JOIN_LIMIT))
            self.cycles, self.cycle_time, self.cycle_us = number, stamp, value
        elif kind == "LISTENER":
            require(
                self.state == "ACCEPTING"
                and number == self.generation + 1
                and not value
            )
            self.generation = number
        else:
            index = STATES.index(self.state) + 1
            require(index < len(STATES) and kind == STATES[index])
            require(not number and not value)
            if kind == "LISTENER_BOUND":
                require(self.permitted)
            if kind == "ACCEPTING":
                self.generation = 1
                self.accepted = clock
            if PHASE[kind] != PHASE[self.state]:
                self.deadline = min(self.end, clock + self.budgets[PHASE[kind]])
            self.state = kind
        self.last = clock

    def awaiting_cycle(self, clock):
        """One-way boundary from verified access to the first engine result."""
        self.check(clock)
        require(
            self.state == "ACCEPTING"
            and not self.ready
            and not self.cycles
            and not self.first_cycle_pending
        )
        self.first_cycle_pending = True
        # Count from initial acceptance, never from this (potentially late)
        # report. Neither another listener nor a heartbeat resets this budget.
        self.deadline = min(self.end, self.accepted + ENGINE_STALL)
        self.check(clock)

    def grant(self, clock):
        self.check(clock)
        require(self.state == "ENGINE_ARMED" and not self.permitted)
        self.permitted = True
        self.granted_us = int(clock * 1e6)


def consistent_cycle(status, report, clock):
    """A CLI challenge may be newer, never older than the corroborated cycle."""
    anchor = status.get("verified")
    if (
        type(anchor) is not list
        or len(anchor) != 2
        or not all(integer(i, 1) for i in anchor)
    ):
        return False
    cycles, stamp = anchor
    diff = report["cycles"] - cycles
    elapsed = report["completed_us"] - stamp
    return (
        0 <= clock - stamp / 1e6 < ENGINE_STALL
        and report["completed_us"] <= int(clock * 1e6)
        and (
            (diff == elapsed == 0)
            or (elapsed > 0 and 0 < diff <= 1 + elapsed // 100000)
        )
    )


def proof(result, identity, generation, stall):
    """Validate the TLS/HMAC observation. Readiness also needs private evidence."""
    require(type(result) is dict and type(result.get("identity")) is list)
    stated = result["identity"]
    require(stated == identity and all(integer(stated[i], 1) for i in (0, 2, 3)))
    require(integer(result.get("pid"), 1) and result["pid"] == identity[3])
    require(integer(result.get("generation"), 1) and result["generation"] == generation)
    require(
        integer(result.get("cycles"))
        and integer(result.get("completed_us"))
        and result.get("mode") in MODES
    )
    if result.get("storage_ok") is not True:
        return "STORAGE"
    if result.get("auth") is not True:
        return "AUTH"
    if result.get("guard_ok") is not True:
        return "C1"
    beats = result.get("beats")
    require(type(beats) is dict and type(beats.get("engine")) is dict)
    engine = beats["engine"]
    age = engine.get("age")
    require(type(age) in (float, int) and 0 <= age <= 1e10 and math.isfinite(age))
    if (
        not result["cycles"]
        or engine.get("state") != "COMPLETED"
        or result.get("cycle_mode") != result["mode"]
    ):
        return "ENGINE"
    if result.get("engine_alive") is not True or age > stall:
        return "STALLED"
    return "OK"
