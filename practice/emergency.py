"""Normally closed admission gate. No SQLite or network calls under the file lock."""

import fcntl
import hashlib
import json
import os
from pathlib import Path
import secrets
import stat
import threading
import time
from contextlib import contextmanager
from weakref import WeakValueDictionary


class Blocked(ValueError):
    def __init__(self):
        super().__init__("Emergência bloqueada ou sem confirmação")


_registry = WeakValueDictionary()
_registry_lock = threading.Lock()


def shared(path):
    path = Path(path).resolve()
    with _registry_lock:
        if (gate := _registry.get(path)) is None:
            gate = _registry[path] = Gate(path)
        return gate


def _record(kind, origin):
    return dict(
        id=secrets.token_hex(16),
        revision=secrets.token_hex(16),
        kind=kind,
        origin=origin[:240],
        at=time.time(),
    )


def _check_file(fd):
    info = os.fstat(fd)
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or stat.S_IMODE(info.st_mode) != 0o600
        or info.st_uid != os.getuid()
    ):
        raise ValueError("Controle de emergência inseguro")


def _sync_folder(path):
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Gate:
    def __init__(self, path):
        self.path = path.with_name(path.name + ".emergency")
        self.lock = path.with_name(path.name + ".emergency.lock")
        self.mutex = threading.Lock()
        self.pending = None
        self.durable = False
        self.logged = False
        self.generation = 0
        self.publishing = 0
        self.error = None

    @contextmanager
    def exclusive(self, bootstrap=False):
        flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
        if bootstrap:
            flags |= os.O_CREAT
        fd = os.open(self.lock, flags, 0o600)
        try:
            _check_file(fd)
            until = time.monotonic() + 0.5
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= until:
                        raise TimeoutError("Controle ocupado")
                    time.sleep(0.005)
            yield fd
        finally:
            os.close(fd)

    def read(self, fd):
        # A dirty byte survives interrupted publication even when the old
        # permission document is still intact.
        os.lseek(fd, 0, 0)
        if os.read(fd, 2) != b"0":
            raise ValueError("Publicação incompleta")
        with os.fdopen(
            os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
        ) as f:
            _check_file(f.fileno())
            raw = f.read(4097)
        digest, body = raw.split(b"\n", 1)
        if len(raw) > 4096 or digest != hashlib.sha256(body).hexdigest().encode():
            raise ValueError("Controle corrompido")
        r = json.loads(body)
        if (
            not isinstance(r, dict)
            or r.get("kind") not in ("CLEAR", "KILL", "FAIL_SAFE")
            or not isinstance(r.get("id"), str)
            or len(r["id"]) != 32
            or not isinstance(r.get("revision"), str)
            or len(r["revision"]) != 32
            or not isinstance(r.get("origin"), str)
            or type(r.get("at")) not in (int, float)
        ):
            raise ValueError("Registro inválido")
        return r

    @staticmethod
    def flag(fd, value):
        os.lseek(fd, 0, 0)
        if os.write(fd, value) != 1:
            raise OSError("Escrita incompleta")
        os.fsync(fd)

    def publish(self, fd, record):
        self.flag(fd, b"!")
        body = json.dumps(record, sort_keys=True, allow_nan=False).encode()
        tmp = self.path.with_suffix(".emergency.tmp")
        tmp.unlink(missing_ok=True)
        with os.fdopen(
            os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600),
            "wb",
        ) as f:
            _check_file(f.fileno())
            f.write(hashlib.sha256(body).hexdigest().encode() + b"\n" + body)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)
        _sync_folder(self.path)
        self.flag(fd, b"0")
        if self.read(fd) != record:
            raise ValueError("Publicação não confirmada")

    def _fault(self, exc):
        with self.mutex:
            if not self.pending:
                self.pending = _record("FAIL_SAFE", "Estado de emergência desconhecido")
                self.generation += 1
                self.logged = False
            self.durable = False
            self.error = type(exc).__name__

    def _adopt(self, record):
        # Called under flock. Never clear a local latch on a disk read.
        with self.mutex:
            if self.publishing or self.error:
                return
            if not self.pending or self.pending["revision"] != record["revision"]:
                self.pending = record
                self.logged = False
                self.generation += 1
            self.durable = True

    def bootstrap(self, db):
        """Called with the SQLite writer before the first cycle. Never trust
        absence as CLEAR after the one-time 6.2 migration."""
        row = db.execute("select ticket,last_stop from emergency_guard").fetchone()
        mode = db.execute("select mode from control").fetchone()[0]
        killed = mode == "KILL"
        try:
            if mode not in ("RUN", "STOP", "PAUSE", "KILL"):
                raise ValueError("Modo desconhecido")
            with self.exclusive(bootstrap=row is None) as fd:
                if (
                    row is None
                    and not os.fstat(fd).st_size
                    and not os.path.lexists(self.path)
                ):
                    r = _record("KILL" if killed else "CLEAR", "Migração 6.2")
                    self.publish(fd, r)
                else:
                    r = self.read(fd)
                if r["kind"] == "CLEAR" and (killed or (row and row[0] != r["id"])):
                    r = _record(
                        "KILL" if killed else "FAIL_SAFE", "Divergência na recuperação"
                    )
                    self.publish(fd, r)
                if r["kind"] != "CLEAR":
                    self._adopt(r)
        except (OSError, ValueError, RecursionError) as exc:
            self._fault(exc)
            r = None
            # A restart after a torn RESET must not create a second emergency
            # under a different identity on every recovery.
            if row and row[1] and mode in ("KILL", "STOP"):
                with self.mutex:
                    if self.pending and self.pending["kind"] == "FAIL_SAFE":
                        self.pending = dict(self.pending, id=row[1])
        if row is None:
            ticket = r["id"] if r and (killed or r["kind"] == "CLEAR") else ""
            db.execute(
                "insert into emergency_guard values(1,?,?)",
                (ticket, ticket if killed else None),
            )
            if killed and ticket:
                from .ledger import event

                event(db, "EMERGENCY_IMPORT", "KILL anterior preservado · " + ticket)

    def trip(self, origin, kind="KILL"):
        start = time.monotonic_ns()
        with self.mutex:
            if kind == "FAIL_SAFE" and self.pending:
                return (time.monotonic_ns() - start) / 1e6
            self.publishing += 1
            self.generation += 1
            # Coalesce repetitions while the writer is busy. Keep the first
            # authenticated origin, invalidate every previously displayed RESET.
            if self.pending and not self.logged and self.pending["kind"] == "KILL":
                record = dict(self.pending, revision=secrets.token_hex(16))
            else:
                record = _record(kind, origin)
            self.pending = record
            self.durable = self.logged = False
            self.error = None
        elapsed = (time.monotonic_ns() - start) / 1e6
        try:
            with self.exclusive() as fd:
                with self.mutex:
                    if record is not self.pending:
                        return elapsed
                self.publish(fd, record)
                with self.mutex:
                    if record is self.pending:
                        self.durable = True
                        self.error = None
        except (OSError, ValueError, RecursionError) as exc:
            self._fault(exc)
        finally:
            with self.mutex:
                self.publishing -= 1
        return elapsed

    def inspect(self):
        try:
            with self.exclusive() as fd:
                r = self.read(fd)
                if r["kind"] != "CLEAR":
                    self._adopt(r)
                else:
                    with self.mutex:
                        if self.pending and not self.publishing:
                            raise ValueError("Controle divergente")
        except (OSError, ValueError, RecursionError) as exc:
            self._fault(exc)
        return self.status()

    def status(self):
        with self.mutex:
            return dict(
                blocked=bool(self.pending),
                persisted=self.durable,
                recorded=self.logged,
                fault=self.error,
                ticket=self.pending["revision"] if self.pending else None,
                incident=self.pending["id"] if self.pending else None,
                publishing=bool(self.publishing),
            )

    def admit(self, ticket, generation):
        """Last check immediately before calling SQLite commit. No time spent
        waiting for SQLite here. After admission the commit is in flight."""
        try:
            with self.exclusive() as fd:
                r = self.read(fd)
                if r["kind"] != "CLEAR":
                    self._adopt(r)
                    raise Blocked()
                if r["id"] != ticket:
                    raise ValueError("Permissão divergente")
                with self.mutex:
                    if self.pending or self.generation != generation:
                        raise Blocked()
        except Blocked:
            raise
        except (OSError, ValueError, RecursionError) as exc:
            self._fault(exc)
            raise Blocked() from exc

    def reset(self, expected, clear):
        """Only after STOP committed. Reject a new KILL even mid-publication."""
        try:
            with self.exclusive() as fd:
                old = self.read(fd)
                with self.mutex:
                    if (
                        self.publishing
                        or old["revision"] != expected
                        or old["kind"] == "CLEAR"
                        or not self.pending
                        or self.pending["revision"] != expected
                        or not self.logged
                        or not self.durable
                    ):
                        raise Blocked()
                try:
                    self.publish(fd, clear)
                    with self.mutex:
                        if (
                            self.pending["revision"] != expected
                            or self.publishing
                            or self.error
                        ):
                            raise Blocked()
                        self.pending = None
                        self.generation += 1
                        self.logged = self.durable = False
                        self.error = None
                except (OSError, ValueError, RecursionError):
                    # Never leave an unconfirmed CLEAR consumable by another
                    # process if the storage still accepts the dirty marker.
                    self.flag(fd, b"!")
                    raise
        except Blocked:
            raise
        except (OSError, ValueError, RecursionError) as exc:
            self._fault(exc)
            raise Blocked() from exc


def protect(db):
    """Mark a monetary or enabling transaction for revalidation at commit."""
    if db.admission is None:
        with db.gate.mutex:
            if db.gate.pending:
                raise Blocked()
            generation = db.gate.generation
        row = db.execute("select ticket from emergency_guard").fetchone()
        if not row:
            db.gate._fault(ValueError("Controle ausente"))
            raise Blocked()
        db.admission = (row[0], generation)
        db.gate.admit(*db.admission)
