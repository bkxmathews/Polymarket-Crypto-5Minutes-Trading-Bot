"""C2. Run physical inspection and online backups in a clean, short-lived process."""

import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import time
from contextlib import contextmanager

if __name__ == "__main__":
    sys.path.append(str(Path(__file__).resolve().parent.parent))
    from practice import forensic
else:
    from . import forensic

_child = None


def _phase(phase, **fields):
    if _child is not None:
        _child.emit("storage", phase=phase, **fields)


MIB = 1024**2
DB = "practice.sqlite"
BLOCK = "storage.block"
MAINT = "c2.maintenance"
MAGIC = b"SQLite format 3\0"
TABLES = set(
    "control decisions diagnostics events fills forecasts lab_orders lab_samples lab_trials orders outcomes receipts results sales sessions specialist_samples".split()
)
# default, min, max
LIMITS = {
    "header": (45, 10, 120),
    "quick": (900, 60, 3600),
    "full": (3600, 300, 86400),
    "backup": (3600, 60, 86400),
    "generations": (6, 3, 48),
    "budget_mib": (2048, 16, 131072),
    "reserve_mib": (1024, 16, 65536),
    "timeout": (60, 5, 300),
    "wal_mib": (128, 8, 1024),
}


class Damage(Exception):
    pass


class Unsafe(Exception):
    pass


class Capacity(Exception):
    pass


def policy(root):
    p = root / "storage.json"
    d = json.loads(p.read_text()) if p.exists() else {}
    if type(d) is not dict or d.keys() - LIMITS.keys():
        raise ValueError("storage.json")
    result = {}
    for key, (value, low, high) in LIMITS.items():
        n = d.get(key, value)
        if type(n) is not int or not low <= n <= high:
            raise ValueError(key)
        result[key] = n
    return result


def classify(exc):
    n = (forensic.sqlcode(exc) or 0) & 255
    if n in (11, 26) or isinstance(exc, Damage):
        return "CORRUPT"
    if n in (5, 6) or isinstance(exc, BlockingIOError):
        return "BUSY"
    if isinstance(exc, TimeoutError):
        return "TIMEOUT"
    if isinstance(exc, Capacity):
        return "CAPACITY"
    if n == 13 or getattr(exc, "errno", None) == errno.ENOSPC:
        return "FULL"
    if isinstance(exc, Unsafe):
        return "UNSAFE"
    if n in (8, 10, 14) or isinstance(exc, OSError):
        return "IO"
    return "ERROR"


@contextmanager
def _connection(db):
    """Preserve damage evidence even if the driver's cleanup also fails."""
    try:
        yield db
    except BaseException as first:
        try:
            db.close()
        except Exception as secondary:
            status = classify(first)
            _phase("primary_error", error=first, critical=True, status=status)
            _phase(
                "cleanup_error",
                error=secondary,
                critical=True,
                status=classify(secondary),
            )
            # An unconfirmed close is not evidence of mere contention. Keep
            # the cause of a known fatal failure and never downgrade it.
            if isinstance(first, Exception) and status not in (
                "CORRUPT",
                "UNSAFE",
                "FULL",
                "IO",
            ):
                raise Unsafe("unconfirmed helper close") from first
        raise
    else:
        db.close()


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def sync(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def private(path, data):
    with os.fdopen(
        os.open(path, os.O_WRONLY | os.O_EXCL | os.O_CREAT, 0o600), "w"
    ) as f:
        json.dump(data, f, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    sync(path.parent)


def read_db(path):
    return sqlite3.connect(
        path.resolve().as_uri() + "?mode=ro",
        uri=True,
        timeout=0.5,
        isolation_level=None,
    )


def header(path):
    if path.is_symlink() or not path.is_file():
        raise Unsafe("missing")
    with path.open("rb") as f:
        data = f.read(24)
        if data[:16] != MAGIC or data[21:24] != bytes([64, 32, 32]):
            raise Damage("signature")


def verify(db, level="full"):
    if level != "header":
        pragma = "integrity_check" if level == "full" else "quick_check"
        if db.execute("pragma " + pragma).fetchall() != [("ok",)]:
            raise Damage("integrity")
        if db.execute("pragma foreign_key_check").fetchone():
            raise Unsafe("foreign_key")
    tables = {
        r[0] for r in db.execute("select name from sqlite_schema where type='table'")
    }
    if not TABLES <= tables:
        raise Unsafe("schema")
    rows = db.execute("select mode,epoch from control").fetchall()
    if len(rows) != 1 or rows[0][0] not in ("STOP", "KILL", "PAUSE", "RUN"):
        raise Unsafe("control")
    if (
        level == "full"
        and db.execute(
            "select 1 from portfolio_v3 where spent>budget or remaining<0 or risk_cost<0 or (pnl is not null and pnl!=(case when winner=side then remaining else 0 end)+proceeds-spent) limit 1"
        ).fetchone()
    ):
        raise Unsafe("portfolio")
    return dict(
        mode=rows[0][0],
        epoch=rows[0][1],
        schema=db.execute("pragma schema_version").fetchone()[0],
        tables=sorted(tables),
    )


def inspect(path, level="full"):
    header(path)
    _phase(
        "inspect_open",
        level=level,
        destination=path.parent.name.startswith(".pending-"),
    )
    with _connection(read_db(path)) as db:
        db.execute("begin")
        if _child is not None:
            db.execute("select 1 from sqlite_schema limit 1").fetchall()
            _phase("inspect_snapshot", level=level)
        result = verify(db, level)
    _phase("inspect_close", level=level)
    return result


def manifest(folder):
    p = folder / DB
    info = json.loads((folder / "manifest.json").read_text())
    if (
        folder.is_symlink()
        or p.is_symlink()
        or info["id"] != folder.name
        or p.stat().st_size != info["bytes"]
        or digest(p) != info["sha256"]
    ):
        raise Unsafe("manifest")
    return info


def size(path):
    try:
        return path.stat().st_size
    except FileNotFoundError:
        return 0


def publish(root, cfg):
    base = root / "backups"
    base.mkdir(mode=0o700, exist_ok=True)
    if base.is_symlink() or base.stat().st_mode & 0o077:
        raise Unsafe("permissions")
    with (base / "lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for p in base.iterdir():
            if (
                re.fullmatch(r"\.pending-[0-9]+-[a-f0-9]{16}", p.name)
                and not p.is_symlink()
            ):
                shutil.rmtree(p)
        return snapshot(root, base, cfg)


def snapshot(root, base, cfg):
    path = root / DB
    header(path)
    wal = Path(str(path) + "-wal")
    used = sum(p.stat().st_size for p in base.rglob("*") if p.is_file())
    name = str(time.time_ns()) + "-" + secrets.token_hex(8)
    temp = base / (".pending-" + name)
    temp.mkdir(mode=0o700)
    copy = temp / DB
    start = time.monotonic()

    def progress(*_):
        if time.monotonic() - start > cfg["timeout"]:
            raise TimeoutError()
        if size(wal) > cfg["wal_mib"] * MIB or (root / BLOCK).exists():
            raise Capacity()

    _phase("source_open", wal=size(wal), main=size(path))
    with _connection(read_db(path)) as db:
        db.execute("begin")
        info = verify(db, "header")
        info["cut"] = time.time()
        _phase("source_snapshot")
        info["counts"] = {
            t: db.execute("select count(*) from " + t).fetchone()[0] for t in TABLES
        }
        expected = (
            db.execute("pragma page_count").fetchone()[0]
            * db.execute("pragma page_size").fetchone()[0]
        )
        if (
            shutil.disk_usage(base).free < expected + cfg["reserve_mib"] * MIB
            or used + expected + 65536 > cfg["budget_mib"] * MIB
        ):
            raise Capacity()
        progress()
        copy.touch(mode=0o600, exist_ok=False)
        with _connection(sqlite3.connect(copy)) as dst:
            _phase("copy", expected=expected)
            db.backup(dst, pages=128, sleep=0.02, progress=progress)
            db.rollback()
            _phase("source_released")
            if dst.execute("pragma journal_mode=delete").fetchone() != ("delete",):
                raise Unsafe()
    _phase("verify_copy")
    result = inspect(copy)
    if any(info[k] != v for k, v in result.items() if k != "schema"):
        raise Unsafe("snapshot")
    with _connection(read_db(copy)) as db:
        if any(
            db.execute("select count(*) from " + k).fetchone()[0] != n
            for k, n in info["counts"].items()
        ):
            raise Unsafe()
    _phase("hash")
    info.update(
        id=name,
        copy_schema=result["schema"],
        bytes=size(copy),
        sha256=digest(copy),
        sqlite=sqlite3.sqlite_version,
    )
    sync(copy)
    private(temp / "manifest.json", info)
    progress()
    folder = base / name
    _phase("publish")
    os.rename(temp, folder)
    sync(base)
    manifest(folder)
    _phase("sealed")
    # Only generations with an intact seal count towards retention.
    good = []
    for old in sorted(base.iterdir(), reverse=True):
        if not re.fullmatch(r"[0-9]+-[a-f0-9]{16}", old.name) or old == folder:
            continue
        try:
            manifest(old)
        except (OSError, ValueError, KeyError, Unsafe, TypeError):
            continue
        good.append(old)
    for old in good[cfg["generations"] - 1 :]:
        progress()
        shutil.rmtree(old)
    sync(base)
    _phase("rotated")
    return dict(
        generation=name, bytes=info["bytes"], sha256=info["sha256"], cut=info["cut"]
    )


def _execute(root, kind, cfg):
    t = time.monotonic()
    try:
        if kind == "backup":
            result = publish(root, cfg)
        else:
            inspect(root / DB, kind)
            result = {}
        status = "OK"
    except Exception as exc:
        status = classify(exc)
        _phase("failure", error=exc, critical=True, status=status)
        result = {}
        if kind == "backup":
            # A bad destination doesn't prove the source is damaged.
            try:
                inspect(
                    root / DB,
                    "header" if status in ("BUSY", "CAPACITY", "TIMEOUT") else "full",
                )
            except Exception as source:
                _phase(
                    "source_failure",
                    error=source,
                    critical=True,
                    status=classify(source),
                )
                return dict(status=classify(source), source=True)
    return dict(
        result,
        status=status,
        source=kind != "backup",
        elapsed=round(time.monotonic() - t, 4),
        cpu=round(time.process_time(), 4),
        wal=size(root / (DB + "-wal")),
        free=shutil.disk_usage(root).free,
    )


def execute(root, kind, cfg):
    try:
        result = _execute(root, kind, cfg)
    except Exception as exc:
        _phase("unhandled", error=exc, critical=True)
        raise
    _phase("finished", status=result["status"])
    if _child and _child.failed:
        result["diagnostic_failures"] = _child.failed
    if _child and _child.fragments:
        result["diagnostic_fragments"] = _child.fragments
    return result


def launch(root, kind, cfg, *, scope="manual"):
    job = time.monotonic_ns()
    proc = subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-B",
            "-S",
            str(Path(__file__).resolve()),
            str(root),
            kind,
            json.dumps(cfg),
            str(os.getpid()),
            scope,
            str(job),
        ],
        close_fds=True,
        stdin=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
    )
    proc.s2_job = dict(job=job, child=proc.pid, kind=kind, scope=scope)
    return proc


def collect(proc, timeout):
    try:
        output = proc.communicate(timeout=timeout)[0]
        if proc.returncode == 0:
            return json.loads(output)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate(timeout=1)
        return dict(status="TIMEOUT", timeout_origin="parent")
    except ValueError:
        pass
    return dict(status="ERROR")


def check(root, kind, cfg, *, scope="manual"):
    return collect(launch(root, kind, cfg, scope=scope), cfg["timeout"])


if __name__ == "__main__":
    import threading

    os.umask(0o077)
    _, folder, kind, raw, parent, scope, job = sys.argv
    _child = forensic.Recorder(Path(folder), helper=True)
    _child.aux = dict(job=int(job), child=os.getpid(), kind=kind, scope=scope)

    def watch():
        while True:
            if os.getppid() != int(parent):
                os._exit(72)
            time.sleep(0.5)

    threading.Thread(target=watch, daemon=True).start()
    _phase("start")
    print(json.dumps(execute(Path(folder), kind, json.loads(raw))))
