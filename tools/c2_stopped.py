"""Compare an already migrated, disabled KILL profile using private scratch copies."""

import fcntl
import hashlib
import json
import os
import shutil
import sys
import tempfile
from contextlib import ExitStack, closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from practice import storage, maintenance, emergency

TABLES = "orders fills receipts results sales lab_orders specialist_samples control emergency_guard".split()


def require(ok):
    if not ok:
        raise ValueError("Estado divergente. Mantenha o serviço parado.")


def summary(root, expected=None, *, fail_safe=False):
    with ExitStack() as locks:
        names = ["supervisor.lock", "worker.lock", storage.DB + ".emergency.lock"]
        if os.path.lexists(root / "s3.family.lock"):
            names.append("s3.family.lock")
        for name in names:
            f = locks.enter_context((root / name).open("rb"))
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        require((root / "disabled").is_file() and not maintenance.blocked(root))
        require(not os.path.lexists(root / (storage.DB + "-journal")))
        with tempfile.TemporaryDirectory(dir=root.parent) as d:
            stage = Path(d)
            for ext in ("", "-wal", "-shm", ".emergency", ".emergency.lock"):
                p = root / (storage.DB + ext)
                if ext in ("-wal", "-shm") and not os.path.lexists(p):
                    continue
                require(p.is_file() and not p.is_symlink())
                q = stage / p.name
                shutil.copyfile(p, q)
                q.chmod(0o600)
                require(storage.digest(p) == storage.digest(q))
            require((root / "disabled").is_file())
            # All database operations below run only on detached files.
            db = stage / storage.DB
            if expected is not None:
                require(storage.digest(db) == expected)
            storage.header(db)
            gate = emergency.shared(db)
            with gate.exclusive() as fd:
                record = gate.read(fd)
            # An automatic C1 trip leaves mode KILL and marker FAIL_SAFE.
            # Require an explicit assertion, never reinterpret CLEAR or reset.
            require(record["kind"] == ("FAIL_SAFE" if fail_safe else "KILL"))
            result = {"marker": storage.digest(gate.path)}
            with closing(storage.read_db(db)) as c:
                require(storage.verify(c)["mode"] == "KILL")
                require(
                    c.execute("select ticket from emergency_guard").fetchall()
                    == [(record["id"],)]
                )
                if fail_safe:
                    require(
                        c.execute("select last_stop from emergency_guard").fetchall()
                        == [(record["id"],)]
                    )
                for table in TABLES:
                    h = hashlib.sha256()
                    count = 0
                    for row in c.execute("select * from " + table + " order by rowid"):
                        h.update(repr(row).encode() + b"\n")
                        count += 1
                    result[table] = [count, h.hexdigest()]
            return result


if __name__ == "__main__":
    os.umask(0o077)
    root = Path.home() / ".poly-practice"
    args = sys.argv[1:]
    fail_safe = args[:1] == ["--expect-fail-safe"]
    if fail_safe:
        args = args[1:]
    if len(args) == 3 and args[0] == "before":
        result = summary(root, args[1], fail_safe=fail_safe)
        with Path(args[2]).open("x") as out:
            json.dump(result, out)
    elif len(args) == 2 and args[0] == "after":
        result = summary(root, fail_safe=fail_safe)
        require(result == json.loads(Path(args[1]).read_text()))
    else:
        raise SystemExit(
            "[--expect-fail-safe] before SHA256 new.json | after existing.json"
        )
    print("KILL · integridade, FKs e vínculo OK", {k: result[k][0] for k in TABLES})
