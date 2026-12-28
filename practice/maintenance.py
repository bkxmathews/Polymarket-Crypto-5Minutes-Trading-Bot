"""Worker-owned C2 monitor. No raw opens of the live SQLite file here."""

import os
import sqlite3
import threading
import time
from . import emergency, forensic, health, lifecycle, storage as st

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
    lifecycle.check()
    if blocked(root):
        raise RuntimeError("C2 · manutenção ou quarentena")
    cfg = st.policy(root)
    path = root / st.DB
    if os.path.lexists(path):
        result = st.check(root, "full", cfg, scope="startup")
        reason = result["status"]
        lifecycle.note("PREFLIGHT_RESULT", status=reason)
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
        self.audit = store.audit
        self.anchor = None
        self.next_anchor = float("inf")

    def release(self):
        if self.anchor is not None:
            db, self.anchor = self.anchor, None
            self.audit.anchor = False
            try:
                db.close()
                self.audit.emit("anchor_close")
            except sqlite3.Error as exc:
                self.trip("IO")
                self.audit.emit("anchor_close_error", error=exc, critical=True)
                raise

    def maintain_wal(self, now):
        # Owned exclusively by the runtime (tick/drain). No application cursor,
        # transaction or writes. Never use an ordinary open() on DB/WAL/SHM.
        if now < self.next_anchor or self.tripped.is_set():
            return
        self.next_anchor = now + 2
        try:
            wal = st.size(self.root / (st.DB + "-wal"))
            if wal >= self.cfg["wal_mib"] * st.MIB:
                # Let the normal last writer reclaim the allocation. No forced
                # checkpoint or deletion. Keep monitoring and backing up.
                self.release()
                return
            if self.anchor is not None:
                return
            db = sqlite3.connect(
                self.store.path.resolve().as_uri() + "?mode=ro",
                uri=True,
                isolation_level=None,
                timeout=0,
            )
            self.anchor = db
            db.execute("pragma query_only=on")
            db.execute("select 1 from sqlite_schema limit 1").fetchall()
            if (
                db.in_transaction
                or db.execute("pragma journal_mode").fetchone()[0] != "wal"
            ):
                self.release()
                self.next_anchor = float("inf")
                self.audit.emit("anchor_unavailable")
                return
            self.audit.anchor = True
            self.audit.emit("anchor_ready", wal=wal)
        except (sqlite3.Error, OSError) as exc:
            status = st.classify(exc)
            if status in FATAL:
                self.trip(status)
            elif forensic.sqlcode(exc) not in (
                sqlite3.SQLITE_BUSY,
                sqlite3.SQLITE_BUSY_RECOVERY,
            ):
                self.store.gate.trip("Falha SQLite · anchor", "FAIL_SAFE")
                self.next_anchor = float("inf")
            self.audit.emit("anchor_error", error=exc, critical=True, status=status)
            self.release()

    def launch(self, kind, scope, late=0):
        self.audit.emit(
            "launch",
            kind=kind,
            scope=scope,
            late_ms=round(late * 1000),
            timeout=self.cfg["timeout"],
        )
        self.process = st.launch(self.root, kind, self.cfg, scope=scope)
        self.audit.aux = self.process.s2_job
        self.audit.emit("launched")

    def collect(self, timeout, phase):
        p = self.process
        result = st.collect(p, timeout)
        self.process = None
        origin = result.get("timeout_origin")
        if not origin and result["status"] == "TIMEOUT":
            origin = "child"
        self.audit.emit(
            "collected",
            phase=phase,
            status=result["status"],
            timeout_origin=origin,
            rc=p.returncode,
            source=result.get("source"),
            wal=result.get("wal"),
            free=result.get("free"),
            elapsed=result.get("elapsed"),
            helper_failures=result.get("diagnostic_failures", 0),
            helper_fragments=result.get("diagnostic_fragments", 0),
        )
        self.audit.aux = None
        return result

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
        self.maintain_wal(now)
        if self.process:
            p = self.process
            if (
                p.poll() is None
                and now - self.started < self.cfg["timeout"]
                and not self.tripped.is_set()
            ):
                return
            result = self.collect(0.1, "tick")
            self.record(self.kind, result)
        if self.tripped.is_set():
            return
        k = min(self.due, key=self.due.get)
        if now >= self.due[k]:
            self.kind = k
            self.started = now
            late = now - self.due[k]
            self.due[k] = now + self.cfg[k]
            try:
                self.launch(k, "periodic", late)
            except OSError as exc:
                self.audit.emit("launch_failed", error=exc, critical=True, kind=k)
                self.record(k, dict(status="IO", source=True))

    def drain(self):
        try:
            if self.process:
                result = self.collect(0.2, "drain")
                if result["status"] == "TIMEOUT":
                    health.log(self.root, "STORAGE_CANCEL", self.kind)
                else:
                    self.record(self.kind, result)
        finally:
            self.release()

    def finish(self, trace):
        self.guard()
        self.kind = "full"
        self.launch(self.kind, "exit")
        trace.emit("launched")
        r = self.collect(self.cfg["timeout"], "finish")
        self.record("full", r)
        health.log(self.root, "STORAGE_EXIT", r["status"])
        if r["status"] != "OK":
            raise RuntimeError("C2 · saída sem confirmação")
