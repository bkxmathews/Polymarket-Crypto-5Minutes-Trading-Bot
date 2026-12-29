"""Bounded drain followed by a separately bounded, read-only exit check."""

from contextlib import contextmanager
import json
import os
import stat
import sys
import threading
import time
from . import health, storage

DRAIN = 10
CLEANUP = 2  # one second to reap the checker, one for report and unlock
MARGIN = 2  # supervisor scheduling and interpreter exit
MAX_CHECK = storage.LIMITS["timeout"][2]


def notice_pipe():
    # Private one-way descriptor from service.py, never passed to helpers.
    raw = os.environ.pop("PRACTICE_EXIT_PIPE", None)
    if raw is None:
        return None
    fd = int(raw)
    if fd <= 2 or not stat.S_ISFIFO(os.fstat(fd).st_mode):
        raise ValueError("exit pipe")
    os.set_inheritable(fd, False)
    return os.fdopen(fd, "wb", buffering=0)


class Trace:
    def __init__(self, runtime, notice=None):
        self.runtime = runtime
        self.notice = notice
        self.started = time.monotonic()
        self.deadline = self.started + DRAIN
        self.phase = "start"
        self.since = self.started
        self.last = None
        self.finished = threading.Event()

    def emit(self, action, **extra):
        s = self.runtime.server
        m = s.store.monitor
        p = m.process
        sessions = getattr(s.engine.lab.connect, "sessions", {}).copy()
        now = time.monotonic()
        info = dict(
            pid=os.getpid(),
            action=action,
            phase=self.phase,
            last=self.last,
            elapsed_ms=round((now - self.started) * 1000),
            left_ms=round((self.deadline - now) * 1000),
            generation=s.generation,
            listener=self.runtime.listener is not None
            and self.runtime.listener.is_alive(),
            handlers=len(s.active),
            engine=s.worker.is_alive(),
            step=getattr(s.engine, "shutdown_step", "cycle"),
            storage=p.pid if p else None,
            kind=m.kind if p else None,
            blocked=m.tripped.is_set(),
            transports=[ch.process.pid for ch in sessions.values()],
            threads=threading.active_count(),
            **extra,
        )
        health.log(s.root, "S1", json.dumps(info, separators=(",", ":")))

    def stacks(self, action):
        # No frame locals, request text, file paths or exception messages.
        frames = {}
        for tid, f in sys._current_frames().items():
            trace = []
            while f and len(trace) < 10:
                trace.append(f.f_code.co_name + "@" + str(f.f_lineno))
                f = f.f_back
            frames[tid] = trace
        self.emit(action, stacks=frames)

    @contextmanager
    def stage(self, phase):
        self.phase = phase
        start = self.since = time.monotonic()
        self.emit("begin")
        try:
            yield
        except BaseException as exc:
            self.emit(
                "failed",
                error=health.error(exc),
                ms=round((time.monotonic() - start) * 1000),
            )
            raise
        self.last = phase
        self.emit("end", ms=round((time.monotonic() - start) * 1000))

    def final_check(self, seconds):
        now = time.monotonic()
        if self.deadline != self.started + DRAIN or now >= self.deadline:
            raise TimeoutError("drain")
        self.deadline = now + seconds + CLEANUP
        if self.notice:
            self.notice.write(str(self.deadline).encode("ascii") + b"\n")

    def watch(self):
        sampled = None
        while not self.finished.wait(0.05):
            now = time.monotonic()
            if now >= self.deadline:
                try:
                    health.log(self.runtime.server.root, "SHUTDOWN_TIMEOUT", self.phase)
                finally:
                    os._exit(70)
            key = (self.phase, self.deadline, self.deadline - now <= 1)
            if sampled != key and (now - self.since >= 2 or self.deadline - now <= 1):
                sampled = key
                try:
                    self.stacks("waiting")
                except Exception:
                    pass  # diagnostics must not disable the hard deadline


class PreparationTrace(Trace):
    """S1's identical hard bounds when startup touched the DB without a runtime."""

    def __init__(self, root, notice):
        super().__init__(None, notice)
        self.root = root

    def emit(self, action, **extra):
        health.log(
            self.root,
            "S1_PREP",
            json.dumps(
                dict(
                    action=action,
                    phase=self.phase,
                    pid=os.getpid(),
                    left_ms=round((self.deadline - time.monotonic()) * 1000),
                    **extra,
                )
            ),
        )
