"""S3. Local process ownership, crash-safe circuit and pre-SQL observation."""

import fcntl
import hashlib
import json
import os
from pathlib import Path
import secrets
import threading
import time
from contextlib import contextmanager

from . import forensic
from .readiness import identifier, integer, now, require

FAMILY = "s3.family.lock"
BUDGET = "s3.budget"
STATE = "s3.state"
BEGIN = "s3.activation.lock"
_LOG_LOCK = threading.Lock()


def opened(path, flags):
    fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        forensic._private(os.fstat(fd))
        return fd
    except BaseException:
        os.close(fd)
        raise


def acquire(path):
    """A lock belongs to the open file description. Never LOCK_UN a shared lease."""
    fd = opened(path, os.O_RDWR | os.O_CREAT)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return os.fdopen(fd, "r+b", buffering=0)
    except BaseException:
        os.close(fd)
        raise


def held(path):
    try:
        with acquire(path):
            return False
    except BlockingIOError:
        return True


def verify_lease(root, fd):
    require(fd > 2)
    os.set_inheritable(fd, False)
    st = os.fstat(fd)
    forensic._private(st)
    require(os.path.samestat(st, (root / FAMILY).lstat()))
    # On Linux/Bionic the duplicate refers to exactly the same flock.
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    require(held(root / FAMILY))


@contextmanager
def serialize(root, timeout=1):
    end = time.monotonic() + timeout
    while True:
        try:
            handle = acquire(root / BEGIN)
            break
        except BlockingIOError:
            if time.monotonic() >= end:
                raise TimeoutError("activation")
            time.sleep(0.01)
    with handle:
        yield


def sync(root):
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def disable(root):
    # Must work even when a frozen worker holds the activation interlock.
    fd = opened(root / "disabled", os.O_CREAT | os.O_WRONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    sync(root)


def encode(data):
    return json.dumps(
        data, sort_keys=True, allow_nan=False, separators=(",", ":")
    ).encode()


def publish(root, name, data, *, durable=True):
    # A single writer under supervisor.lock. STATE is an expendable hint to
    # the CLI, never authorization. BUDGET is durable before each fork.
    payload = encode(data)
    require(len(payload) < 3900)
    packet = encode([data, hashlib.sha256(payload).hexdigest()])
    tmp = root / ("." + name + ".tmp")
    tmp.unlink(missing_ok=True)
    fd = opened(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    try:
        if os.write(fd, packet) != len(packet):
            raise OSError("short")
        if durable:
            os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, root / name)
    if durable:
        sync(root)


def read(path):
    fd = opened(path, os.O_RDONLY)
    try:
        raw = os.read(fd, 4097)
    finally:
        os.close(fd)
    require(len(raw) <= 4096)
    data, digest = json.loads(raw)
    require(
        type(data) is dict
        and encode([data, digest]) == raw
        and hashlib.sha256(encode(data)).hexdigest() == digest
    )
    return data


class Journal:
    """Fixed vocabulary only. No raw IPC, error text, requests, env or arguments."""

    def __init__(self, root, role, instance, attempt=0):
        require(identifier(instance) and role in ("supervisor", "worker", "cli"))
        self.root, self.role = root, role
        self.instance, self.attempt = instance, attempt
        self.lost = 0

    def note(self, event, *, exc=None, **fields):
        try:
            with _LOG_LOCK:
                data = dict(
                    v=1,
                    utc_ns=time.time_ns(),
                    mono_ns=time.monotonic_ns(),
                    elapsed_us=int(now() * 1e6),
                    pid=os.getpid(),
                    instance=self.instance,
                    attempt=self.attempt,
                    event=event,
                    lost=self.lost,
                    **fields,
                )
                if exc is not None:
                    data["chain"] = forensic.describe(exc)[0][:3]
                line = encode(data) + b"\n"
                require(len(line) <= forensic.MAX_LINE)
                # CLI writes are serialized separately from worker/supervisor.
                if self.role == "cli":
                    with acquire(self.root / "s3.cli.lock"):
                        forensic._append(self.root, "s3-cli", line, False)
                else:
                    forensic._append(self.root, "s3-" + self.role, line, False)
                self.lost = 0
        except Exception:
            self.lost += 1


def boot_id():
    try:
        value = (
            Path("/proc/sys/kernel/random/boot_id").read_text().strip().replace("-", "")
        )
        return value if identifier(value) else None
    except (OSError, ValueError):
        return None


class Circuit:
    """Four replacements per 600 s. Five consecutive failures latch even if slow.

    A reservation survives a supervisor crash. A confirmed orderly stop is
    not a failure. Across uncertain boots, never age out charges using UTC.
    """

    def __init__(self, root, journal):
        self.root, self.journal = root, journal
        self.boot = boot_id()
        self.marks, self.failures, self.pending, self.block = [], 0, False, ""
        try:
            row = read(root / BUDGET)
        except FileNotFoundError:
            if os.path.lexists(root / STATE):
                raise ValueError("missing circuit")
            return
        require(
            set(row)
            == {"version", "boot", "marks", "failures", "pending", "block", "at"}
        )
        require(
            integer(row["version"], 1, 1)
            and integer(row["at"])
            and (row["boot"] is None or identifier(row["boot"]))
            and integer(row["failures"], 0, 5)
            and type(row["pending"]) is bool
            and row["block"] in ("", "HELPER", "LIMIT")
        )
        marks = row["marks"]
        require(
            type(marks) is list
            and len(marks) <= 5
            and all(integer(x, 0, row["at"]) for x in marks)
            and sorted(marks) == marks
        )
        self.failures, self.pending, self.block = (
            row["failures"],
            row["pending"],
            row["block"],
        )
        t = int(now() * 1000)
        self.marks = (
            marks
            if (self.boot and self.boot == row["boot"] and t >= row["at"])
            else [t] * len(marks)
        )
        if self.pending:
            self.finish(True, "INTERRUPTED")

    def _trim(self):
        t = int(now() * 1000)
        self.marks = [v for v in self.marks if t - v < 600000]
        return t

    def save(self, cause):
        publish(
            self.root,
            BUDGET,
            dict(
                version=1,
                boot=self.boot,
                at=int(now() * 1000),
                marks=self.marks,
                failures=self.failures,
                pending=self.pending,
                block=self.block,
            ),
        )
        self.journal.note(
            "CIRCUIT",
            cause=cause,
            failures=self.failures,
            count=len(self.marks),
            pending=self.pending,
            block=self.block,
        )

    def reserve(self):
        self._trim()
        require(
            not self.pending
            and not self.block
            and len(self.marks) < 5
            and self.failures < 5
        )
        self.pending = True
        self.save("RESERVE")

    def confirmed(self):
        if self.failures:
            self.failures = 0
            self.save("READY")

    def finish(self, failed, cause, *, unsafe=False):
        t = self._trim()
        if failed and self.pending:
            self.failures = min(5, self.failures + 1)
            self.marks = (self.marks + [t])[-5:]
        self.pending = False
        if self.failures >= 5 or len(self.marks) >= 5:
            self.block = "LIMIT"
        if unsafe:
            self.block = "HELPER"
        self.save(cause)


def acknowledge(root):
    """Only called with supervisor, worker and family locks, service disabled."""
    if not (root / "disabled").is_file():
        raise RuntimeError("disabled")
    path = root / BUDGET
    if os.path.lexists(path):
        # Preserve an unreadable record for offline inspection as well.
        os.replace(path, root / ("s3.previous-" + secrets.token_hex(8)))
        sync(root)
    publish(
        root,
        BUDGET,
        dict(
            version=1,
            boot=boot_id(),
            at=int(now() * 1000),
            marks=[],
            failures=0,
            pending=False,
            block="",
        ),
    )
