"""Worker-owned C2 monitor. No raw opens of the live SQLite file here."""

import os
import sqlite3
import threading
import time
from . import emergency, health, storage as st

FATAL = {"CORRUPT", "UNSAFE", "FULL", "IO"}


def blocked(root):
    return any(os.path.lexists(root / name) for name in (st.BLOCK, st.MAINT))


def isolate(root, gate, reason):
    gate.trip("Armazenamento · " + reason, "FAIL_SAFE")
    try:
        st.private(root / st.BLOCK, dict(at=time.time(), status=reason))
    except OSError:
        pass
    try:
        health.log(root, "STORAGE_BLOCK", reason)
    except OSError:
        pass


def before(root):
    if blocked(root):
        raise RuntimeError("C2 · manutenção ou quarentena")
    cfg = st.policy(root)
    path = root / st.DB
    if os.path.lexists(path):
        result = st.check(root, "full", cfg)
        reason = result["status"]
    elif any(root.glob("practice.sqlite*")) or (root / "backups").exists():
        reason = "UNSAFE"
    else:
        return cfg
    if reason != "OK":
        if reason in FATAL:
            # Startup precedes Ledger.bootstrap. Adopt any durable KILL before
            # signalling FAIL_SAFE so that its identity survives quarantining.
            gate = emergency.shared(path)
            gate.inspect()
            isolate(root, gate, reason)
        raise RuntimeError("C2 · verificação inicial " + reason)
    return cfg


class Monitor:
    def __init__(self, root, store, cfg):
        self.root = root
        self.store = store
        self.cfg = cfg
        self.process = None
        self.tripped = threading.Event()
        self.lock = threading.Lock()
        self.report = {}
        now = time.monotonic()
        self.due = {k: now + cfg[k] for k in ("header", "quick", "full", "backup")}
        # Don't postpone backups indefinitely across short service runs.
        self.due["backup"] = now + 5
        self.failures = 0
        store.monitor = self

    def trip(self, reason):
        with self.lock:
            if self.tripped.is_set():
                return
            self.tripped.set()
            self.report = dict(self.report, blocked=reason)
        isolate(self.root, self.store.gate, reason)

    def guard(self):
        if self.tripped.is_set():
            raise sqlite3.DatabaseError("C2 · gravação bloqueada")

    def record(self, kind, result):
        status = result["status"]
        with self.lock:
            self.report = dict(self.report, **{kind: dict(result, at=time.time())})
        if status in FATAL and result.get("source"):
            self.trip(status)
        if status != "OK" or kind == "backup":
            try:
                health.log(self.root, "STORAGE_" + kind.upper(), status)
            except OSError:
                self.trip("IO")
        if kind == "backup" and not result.get("source"):
            if status != "OK":
                self.due[kind] = time.monotonic() + min(300, self.cfg[kind])
            return
        self.failures = 0 if status == "OK" else self.failures + 1
        if status in FATAL or self.failures >= 3:
            self.trip(status)
        elif status != "OK":
            self.due[kind] = time.monotonic() + 10

    def tick(self):
        now = time.monotonic()
        if self.process:
            p = self.process
            if (
                p.poll() is None
                and now - self.started < self.cfg["timeout"]
                and not self.tripped.is_set()
            ):
                return
            result = st.collect(p, 0.1)
            self.process = None
            self.record(self.kind, result)
        if self.tripped.is_set():
            return
        k = min(self.due, key=self.due.get)
        if now >= self.due[k]:
            self.kind = k
            self.started = now
            self.due[k] = now + self.cfg[k]
            try:
                self.process = st.launch(self.root, k, self.cfg)
            except OSError:
                self.record(k, dict(status="IO", source=True))

    def drain(self):
        if self.process:
            result = st.collect(self.process, 0.2)
            self.process = None
            if result["status"] == "TIMEOUT":
                health.log(self.root, "STORAGE_CANCEL", self.kind)
            else:
                self.record(self.kind, result)

    def finish(self, trace):
        self.guard()
        self.kind = "full"
        self.process = st.launch(self.root, self.kind, self.cfg)
        trace.emit("launched")
        r = st.collect(self.process, self.cfg["timeout"])
        self.process = None
        self.record("full", r)
        health.log(self.root, "STORAGE_EXIT", r["status"])
        if r["status"] != "OK":
            raise RuntimeError("C2 · saída sem confirmação")
