"""S2. Only retry *admission*. A caller and its COMMIT are each run at most once."""

from collections import deque
from contextlib import contextmanager
import sqlite3
import threading
import time

from . import forensic, storage

BUSY = (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_BUSY_RECOVERY)
SLICE = 0.100
MAX_ATTEMPTS = 64


class Cancelled(sqlite3.OperationalError):
    """No application statement was started. KILL or shutdown won admission."""


class AdmissionTimeout(sqlite3.OperationalError):
    """Local deadline, not a fabricated SQLite result code."""


class Writers:
    """FIFO until BEGIN, not until COMMIT. No lock held across DB or user code."""

    def __init__(self):
        self.lock = threading.Lock()
        self.waiters = deque()
        self.active = None

    @contextmanager
    def turn(self, tx):
        if not tx.write or not tx.budget:
            # In particular C1 reconciliation never joins the line.
            yield
            return
        ready = threading.Event()
        with self.lock:
            if not self.waiters:
                ready.set()
            self.waiters.append(ready)
        try:
            if not ready.is_set():
                tx.phase = "writer_queue"
                try:
                    while True:
                        tx.check()
                        if ready.wait(min(0.025, tx.remaining())):
                            tx.check()
                            break
                finally:
                    tx.queue_ms = tx.elapsed()
            yield
        finally:
            with self.lock:
                self.waiters.remove(ready)
                if self.waiters:
                    self.waiters[0].set()


def _active(db):
    try:
        return db.in_transaction if db is not None else None
    except Exception:
        return None


class Transaction:
    def __init__(self, store, write, timeout, site):
        self.store, self.write, self.site = store, write, site
        self.budget = max(0, min(timeout, 5))
        self.db = None
        self.owner = None
        self.phase = "guard"
        self.attempts = 0
        self.busy_ms = self.backoff_ms = self.queue_ms = 0
        self.codes = []
        self.admission_ms = None
        self.observed = {}
        self.rollback_failed = False
        self.result = "not_started"
        self.hold_ms = None

    def elapsed(self):
        return round((time.monotonic_ns() - self.started) / 1e6, 3)

    def remaining(self):
        return max(0, (self.deadline - time.monotonic_ns()) / 1e9)

    def guard(self):
        if self.store.monitor:
            self.store.monitor.guard()

    def check(self, *, deadline=True):
        self.guard()
        task = forensic.TASK.get()
        if self.store.gate.generation != self.generation or (
            task and task[3] is not None and task[3].is_set()
        ):
            raise Cancelled()
        if deadline and self.remaining() <= 0:
            raise AdmissionTimeout()

    def note(self, event, error=None, critical=False):
        try:
            self._note(event, error, critical)
        except Exception:
            # Event construction and emission must not change a transaction.
            self.store.audit.failed += 1

    def _note(self, event, error, critical):
        # No SQL (including PRAGMAs), driver messages or user input here.
        self.store.audit.emit(
            event,
            error=error,
            critical=critical,
            operation=self.site,
            admission_ms=self.admission_ms,
            connected=self.db is not None,
            slice_ms=int(SLICE * 1000),
            storage_class=storage.classify(error)
            if isinstance(error, sqlite3.Error)
            else None,
            tx=self.started,
            write=self.write,
            phase=self.phase,
            result=self.result,
            local_writer=self.store.writers.active,
            hold_ms=self.hold_ms,
            active=_active(self.db),
            attempts=self.attempts,
            budget_ms=round(self.budget * 1000),
            queue_ms=self.queue_ms,
            busy_call_ms=round(self.busy_ms, 3),
            backoff_ms=round(self.backoff_ms, 3),
            elapsed_ms=self.elapsed(),
            busy_codes=list(self.codes),
            incident=forensic.tag(self.store.gate.status()["incident"]),
            **self.observed,
        )

    def failure(self, error, *, cleanup=False):
        # Unknown COMMIT outcomes, failed cleanup and engine SQL failures are
        # unsafe even when a caller (e.g. a lab veto handler) could catch them.
        self.observed = forensic.observation(self.store.audit)
        if not cleanup and isinstance(error, Cancelled):
            self.note("admission_cancelled", error)
            return
        status = storage.classify(error) if isinstance(error, sqlite3.Error) else None
        external_busy = self.phase in ("begin", "snapshot", "writer_queue") and (
            forensic.sqlcode(error) in BUSY or isinstance(error, AdmissionTimeout)
        )
        if self.store.monitor and status in ("CORRUPT", "UNSAFE", "FULL", "IO"):
            self.store.monitor.trip(
                status + "_" + (forensic.sqlname(error) or "UNKNOWN")
            )
        elif (
            cleanup
            or self.phase == "commit"
            or (
                (status or self.phase != "body")
                and self.budget
                and (forensic.TASK.get() or (self.store.monitor and not external_busy))
            )
        ):
            origin = (
                "Falha do motor · " + forensic.error_type(error)
                if forensic.TASK.get()
                else "Falha SQLite · " + self.phase
            )
            self.store.gate.trip(origin, "FAIL_SAFE")
        if not self.budget and external_busy:
            self.note("reconcile_pending", error)
        elif (
            cleanup
            or status
            or self.phase != "body"
            or not isinstance(error, ValueError)
        ):
            self.note("cleanup_error" if cleanup else "tx_error", error, True)

    def rollback(self):
        """Never lose the initiating exception if the compensating step fails."""
        if _active(self.db) is False:
            return True
        previous = self.phase
        self.phase = "rollback"
        try:
            self.db.rollback()
            if _active(self.db) is not False:
                # A failed or indeterminate rollback cannot authorize a retry.
                raise sqlite3.DatabaseError("Unconfirmed rollback")
            if previous not in ("begin", "snapshot"):
                self.note("rolled_back")
            return True
        except BaseException as error:
            self.rollback_failed = True
            self.failure(error, cleanup=True)
            return False
        finally:
            self.phase = previous

    def acquire(self):
        self.phase = "connect"
        if self.budget:
            self.check()
        self.db = self.store.connect(min(self.remaining(), SLICE))
        while True:
            self.attempts += 1
            self.phase = "begin"
            t = time.monotonic_ns()
            try:
                self.db.execute("begin immediate" if self.write else "begin")
                if not self.write:
                    # Deferred BEGIN alone holds no snapshot. Establish it before
                    # any application code can run, including control() reads.
                    self.phase = "snapshot"
                    self.db.execute("select 1 from sqlite_schema limit 1").fetchall()
            except sqlite3.OperationalError as error:
                code = forensic.sqlcode(error)
                if code not in BUSY:
                    raise
                self.observed = forensic.observation(self.store.audit)
                self.busy_ms += (time.monotonic_ns() - t) / 1e6
                if code not in self.codes:
                    self.codes.append(code)
                if not self.budget:
                    raise
                self.check(deadline=False)
                if self.attempts >= MAX_ATTEMPTS or not self.remaining():
                    raise
                if not self.rollback():
                    raise
                if self.attempts == 1:
                    self.note("admission_retry", error)
                self.observed = {}
                t = time.monotonic_ns()
                time.sleep(
                    min(self.remaining(), 0.005 * 2 ** min(self.attempts - 1, 4))
                )
                self.backoff_ms += (time.monotonic_ns() - t) / 1e6
                self.check(deadline=False)
                if not self.remaining():
                    raise  # preserve the actual SQLite error
                self.phase = "configure"
                self.db.execute(
                    f"pragma busy_timeout={int(min(self.remaining(), SLICE) * 1000)}"
                )
                continue
            break
        if self.budget:
            self.check()
            self.phase = "configure"
            # Preserve the native body/commit policy. There is no outer retry.
            self.db.execute(f"pragma busy_timeout={int(self.budget * 1000)}")
        self.result = "in_progress"
        self.admission_ms = self.elapsed()
        if self.write and self.budget:
            self.owner = dict(
                tx=self.started,
                operation=self.site,
                thread=getattr(threading, "get_native_id", threading.get_ident)(),
                since_ns=time.monotonic_ns(),
            )
            with self.store.writers.lock:
                self.store.writers.active = self.owner
        if self.codes or self.admission_ms >= 100:
            self.note("admitted")

    @contextmanager
    def run(self):
        self.started = time.monotonic_ns()
        self.deadline = self.started + int(self.budget * 1e9)
        self.generation = self.store.gate.generation
        failed = False
        try:
            self.guard()
            with self.store.writers.turn(self):
                self.acquire()
            acquired = time.monotonic_ns()
            self.phase = "body"
            yield self.db
            self.phase = "guard"
            self.guard()
            if self.db.admission:
                self.store.gate.admit(*self.db.admission)
            self.phase = "commit"
            self.result = "uncertain"
            self.db.commit()
            self.result = "committed"
            self.hold_ms = (time.monotonic_ns() - acquired) / 1e6
            if self.codes:
                self.note("recovery_committed")
            elif self.write and self.hold_ms >= 100:
                self.note("slow_writer")
            if self.write:
                with self.store.timing_lock:
                    self.store.write_ms.append(
                        ((acquired - self.started) / 1e6, self.hold_ms)
                    )
        except BaseException as error:
            failed = True
            self.failure(error)
            if self.db is not None and not self.rollback_failed:
                self.rollback()
            raise
        finally:
            if self.owner is not None:
                with self.store.writers.lock:
                    if self.store.writers.active is self.owner:
                        self.store.writers.active = None
            if self.db is not None:
                self.phase = "close"
                try:
                    self.db.close()
                except BaseException as error:
                    self.failure(error, cleanup=True)
                    if not failed:
                        raise
