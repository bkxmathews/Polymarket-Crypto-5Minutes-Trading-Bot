"""Bounded S2 diagnostics. No SQL, driver text, arguments, locals or user data."""

from collections import deque
from contextvars import ContextVar
from datetime import datetime, timezone
import hashlib
import itertools
import json
import os
from pathlib import Path
import sqlite3
import stat
import threading
import time


# One writer per stream. The worker lock serializes servers, C2 serializes helpers.
MAX_LINE = 8192
MAX_FILE = 2 * 1024 * 1024
CRITICAL_FILE = 512 * 1024
FILES = 4
NORMAL, CRITICAL = 96, 24
TASK = ContextVar("s2_task", default=None)
_sequence = itertools.count(1)
_MODULES = frozenset(
    "ledger transactions risk emergency engine settlement lab paper experts exits "
    "storage maintenance web shutdown diagnostics forensic adaptive access "
    "migration quant learning capital strategy replay telemetry metrics evaluation "
    "research market underlying feeds transport health readiness lifecycle custody supervision".split()
)
_MESSAGES = {
    1: "sql_error",
    5: "busy",
    6: "locked",
    8: "read_only",
    9: "interrupted",
    10: "io",
    11: "corrupt",
    13: "full",
    14: "open_failed",
    19: "constraint",
    26: "not_database",
    261: "busy_recovery",
    517: "busy_snapshot",
    773: "busy_timeout",
}


def sqlcode(exc):
    if isinstance(exc, sqlite3.Error):
        try:
            value = getattr(exc, "sqlite_errorcode", None)
        except Exception:
            return None
        if type(value) is int and 0 <= value < 2**31:
            return value
    return None


def sqlname(exc):
    try:
        name = getattr(exc, "sqlite_errorname", None)
    except Exception:
        return None
    code = sqlcode(exc)
    if (
        code is not None
        and type(name) is str
        and name.startswith("SQLITE_")
        and len(name) <= 64
        and getattr(sqlite3, name, None) == code
    ):
        return name
    return None


def tag(incident):
    # Never persist a C1 ticket or a reset token in diagnostics.
    if type(incident) is str and incident.isascii():
        return hashlib.sha256(incident.encode("ascii")).hexdigest()[:20]
    return None


def site(frame, lineno=None):
    mod = frame.f_globals.get("__name__", "")
    if type(mod) is not str:
        return "external"
    short = mod.removeprefix("practice.")
    if mod == "__main__" and Path(frame.f_code.co_filename).name == "storage.py":
        short = "storage"
    if short not in _MODULES:
        return "external"
    return f"{short}.{frame.f_code.co_name[:48]}@{lineno or frame.f_lineno}"


def _error_module(exc):
    t = type(exc)
    module = t.__module__
    if module == "__main__" and t.__name__ in ("Damage", "Unsafe", "Capacity"):
        return module  # isolated storage.py runs as a script
    if type(module) is str and (
        module in ("builtins", "sqlite3")
        or module.removeprefix("practice.") in _MODULES
    ):
        return module
    return "external"


def error_type(exc):
    return type(exc).__name__[:48] if _error_module(exc) != "external" else "OtherError"


def observation(journal):
    """Bounded snapshot before any C1 publication or other potential wait."""
    try:
        return dict(
            observed_ns=time.monotonic_ns(),
            observed_utc_ns=time.time_ns(),
            observed_aux=journal.aux,
        )
    except Exception:
        journal.failed += 1
        return {}


def describe(exc):
    """Copy bounded, primitive metadata at the producer. Keep no exception alive."""
    pending, seen, chain = [(exc, None, "root")], set(), []
    while pending and len(chain) < 5:
        e, parent, relation = pending.pop()
        if id(e) in seen:
            continue
        seen.add(id(e))
        primary = code = sqlcode(e)
        if code is not None:
            primary = code & 255
        frames = deque(maxlen=10)
        tb, depth = e.__traceback__, 0
        while tb is not None and depth < 96:
            frames.append(site(tb.tb_frame, tb.tb_lineno))
            tb = tb.tb_next
            depth += 1
        token = getattr(e, "_s2_id", None)
        if type(token) is not int:
            token = next(_sequence)
            try:
                e._s2_id = token
            except Exception:
                pass
        errno = getattr(e, "errno", None)
        chain.append(
            dict(
                error_id=token,
                parent=parent,
                link=relation,
                type=error_type(e),
                module=_error_module(e),
                primary=primary,
                extended=code,
                sqlite_errorname=sqlname(e),
                message=_MESSAGES.get(code, _MESSAGES.get(primary, "unknown")),
                errno=errno if type(errno) is int else None,
                frames=list(frames),
                truncated=depth > frames.maxlen,
            )
        )
        for rel, other in (("context", e.__context__), ("cause", e.__cause__)):
            if other is not None and id(other) not in seen:
                pending.append((other, token, rel))
    return chain, any(id(item[0]) not in seen for item in pending)


def _append(root, stream, data, critical):
    # Files are never shared with the auth store, database, C1 or transports.
    path = root / ("s2-" + stream + ".jsonl")

    def checked():
        try:
            st = path.lstat()
        except FileNotFoundError:
            return 0
        _private(st)
        return st.st_size

    limit = CRITICAL_FILE if stream == "critical" else MAX_FILE
    if checked() + 1 + len(data) > limit:
        for index in range(FILES - 1, 0, -1):
            prev = Path(f"{path}.{index - 1}") if index > 1 else path
            if prev.exists():
                os.replace(prev, f"{path}.{index}")
    fd = os.open(
        path,
        os.O_APPEND | os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
        0o600,
    )
    try:
        info = os.fstat(fd)
        _private(info)
        separated = False
        if info.st_size:
            # Preserve a torn tail as evidence, but never glue it to the next
            # event. O_APPEND still places this single write at the end.
            os.lseek(fd, -1, os.SEEK_END)
            if os.read(fd, 1) != b"\n":
                data = b"\n" + data
                separated = True
        if os.write(fd, data) != len(data):
            raise OSError("partial")
        if critical:
            os.fsync(fd)
    finally:
        os.close(fd)
    if critical:
        directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    return separated


def _private(st):
    if (
        not stat.S_ISREG(st.st_mode)
        or st.st_nlink != 1
        or st.st_uid != os.getuid()
        or st.st_mode & 0o077
    ):
        raise PermissionError("untrusted diagnostic file")


class Recorder:
    """One bounded worker queue with reserved critical slots. Children write locally."""

    def __init__(self, root, *, helper=False):
        self.root = Path(root)
        self.helper = helper
        self.instance = time.monotonic_ns()
        self.normal, self.urgent = deque(), deque()
        self.dropped = self.failed = self.written = self.fragments = 0
        self.ready = threading.Condition()
        self.closing = False
        self.thread = None
        self.aux = None
        self.anchor = None
        self.last_mode = None

    def start(self):
        try:
            self.thread = threading.Thread(
                target=self._run, name="s2-journal", daemon=True
            )
            self.thread.start()
        except Exception:
            self.failed += 1
            self.thread = None

    def stats(self):
        return dict(
            dropped=self.dropped,
            failed=self.failed,
            written=self.written,
            fragments=self.fragments,
            queued=len(self.normal) + len(self.urgent),
            active=bool(self.thread and self.thread.is_alive()),
        )

    def emit(self, event, *, error=None, critical=False, **fields):
        """Only static event/phase labels and internal numeric or categorical fields."""
        try:
            ns = time.time_ns()
            item = dict(
                v=1,
                release="C2-S2",
                seq=next(_sequence),
                instance=self.instance,
                pid=os.getpid(),
                ppid=os.getppid(),
                thread=getattr(threading, "get_native_id", threading.get_ident)(),
                utc=datetime.fromtimestamp(ns // 10**9, timezone.utc).strftime(
                    "%Y-%m-%dT%H:%M:%S"
                )
                + f".{ns % 10**9:09d}Z",
                mono_ns=time.monotonic_ns(),
                event=event,
                **fields,
            )
            if hasattr(time, "CLOCK_BOOTTIME"):
                try:
                    item["boot_ns"] = time.clock_gettime_ns(time.CLOCK_BOOTTIME)
                except (OSError, ValueError, AttributeError):
                    pass
            aux = self.aux
            if aux:
                item["aux"] = aux
            if not self.helper:
                item["wal_anchor"] = self.anchor
                item["last_mode"] = self.last_mode
            task = TASK.get()
            if task:
                item.update(cycle=task[0], task=task[1], role=task[2])
            if error is not None:
                item["errors"], item["chain_truncated"] = describe(error)
            if self.helper:
                self._write(item, critical)
                return
            with self.ready:
                q = self.urgent if critical else self.normal
                if self.closing or len(q) >= (CRITICAL if critical else NORMAL):
                    self.dropped += 1
                    return
                q.append(item)
                self.ready.notify()
        except Exception:
            self.failed += 1

    def _write(self, item, critical):
        try:

            def encode():
                return (
                    json.dumps(item, separators=(",", ":"), allow_nan=False) + "\n"
                ).encode()

            data = encode()
            if len(data) > MAX_LINE and "errors" in item:
                # Retain the chain and codes even for long nested call stacks.
                for node in item["errors"]:
                    if len(node["frames"]) > 2:
                        node["frames"] = node["frames"][-2:]
                        node["truncated"] = True
                data = encode()
            if len(data) > MAX_LINE:
                raise ValueError("oversize")
            stream = "helper" if self.helper else "critical" if critical else "worker"
            if _append(self.root, stream, data, critical):
                self.fragments += 1
            self.written += 1
        except Exception:
            self.failed += 1

    def _run(self):
        while True:
            with self.ready:
                self.ready.wait_for(lambda: self.closing or self.urgent or self.normal)
                critical = bool(self.urgent)
                if not critical and not self.normal:
                    return
                item = (self.urgent if critical else self.normal).popleft()
            self._write(item, critical)

    def stop(self):
        with self.ready:
            self.closing = True
            self.ready.notify()
        if self.thread:
            self.thread.join(0.25)
            if self.thread.is_alive():
                self.failed += 1
        return self.stats()
