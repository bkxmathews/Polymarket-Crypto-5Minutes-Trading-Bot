"""One incident only. No header repair. Verify or explicitly install in KILL."""

from contextlib import ExitStack, closing
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
from practice import access, maintenance, storage as st  # noqa: E402

ORIGINAL = "8d412c96ce99b72af45fd5fdb4831a1b4430a92343b30788d0d04e4737188b0e"
OLD = "backup-fase62-1797919388652182100.sqlite"
FIN = "orders fills receipts results sales lab_orders".split()
COUNTS = dict(
    control=1,
    decisions=34367,
    diagnostics=9,
    events=6211,
    fills=8,
    forecasts=1489,
    lab_orders=0,
    lab_samples=1475,
    lab_trials=2706,
    orders=10,
    outcomes=561,
    receipts=10,
    results=8,
    sales=0,
    sessions=15,
    specialist_samples=1231,
)
MARKERS = [st.DB + ".emergency", st.DB + ".emergency.lock"]


def need(ok, why):
    if not ok:
        raise RuntimeError(why)


def regular(path):
    info = path.lstat()
    need(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "Arquivo inesperado")
    for ending in ("-wal", "-shm", "-journal"):
        need(
            not os.path.lexists(str(path) + ending),
            "Sidecars presentes. Preserve o conjunto",
        )


def binary(original, duplicate, candidate, old):
    for f in original, duplicate, candidate, old:
        regular(f)
    need(st.digest(original) == st.digest(duplicate) == ORIGINAL, "SHA-256 do original")
    need(
        original.stat().st_size == candidate.stat().st_size == 126005248
        and old.stat().st_size == 35807232,
        "Tamanho",
    )
    with original.open("rb") as a, candidate.open("rb") as b, old.open("rb") as g:
        need(a.read(24)[:5] == bytes.fromhex("1703030013"), "Assinatura C2")
        prefix = b.read(24)
        need(prefix == g.read(24) and prefix[:16] == st.MAGIC, "Cabeçalho")
        while True:
            data = a.read(1048576)
            need(data == b.read(1048576), "Sufixo alterado")
            if not data:
                break
        b.seek(0)
        h = b.read(101)
        need(
            h[24:28] == h[92:96]
            and h[100] == 5
            and int.from_bytes(h[28:32], "big") == 30763
            and h[16:18] == b"\x10\0",
            "Metadados",
        )
    return st.digest(candidate)


def copy_new(source, dest):
    with source.open("rb") as f, dest.open("xb") as out:
        os.fchmod(out.fileno(), 0o600)
        shutil.copyfileobj(f, out, 1048576)
        out.flush()
        os.fsync(out.fileno())
    st.sync(dest.parent)
    need(st.digest(source) == st.digest(dest), "Cópia divergente")


def rows(db, table, limit=None):
    h = hashlib.sha256()
    for row in db.execute(
        "select * from " + table + " order by rowid limit ?",
        (limit if limit is not None else -1,),
    ):
        h.update(repr(row).encode() + b"\n")
    return h.digest()


def semantic(db):
    need(db.execute("pragma freelist_count").fetchone() == (0,), "freelist")
    need(
        {t: db.execute("select count(*) from " + t).fetchone()[0] for t in COUNTS}
        == COUNTS,
        "Contagens C2",
    )
    need(
        db.execute(
            "select count(x),count(case when x is not null then winner end) from specialist_samples left join outcomes using(cid)"
        ).fetchone()
        == (506, 496),
        "Vetores",
    )
    need(
        dict(
            db.execute(
                "select winner,count(*) from outcomes where source='CLOB.closed.tokens.winner' group by winner"
            )
        )
        == dict(UP=319, DOWN=242),
        "Resultados",
    )
    for sql in (
        "select x,report,prior from specialist_samples",
        "select x,data,prior from lab_samples",
        "select market,details,up from forecasts",
    ):
        for a, b, p in db.execute(sql):
            if a is not None:
                json.loads(a)
            json.loads(b)
            need(0 <= float(p) <= 1, "Probabilidade")
    need(
        not db.execute(
            "select 1 from orders where state in ('ACK','RESERVED','UNKNOWN')"
        ).fetchone(),
        "Pendências",
    )
    for oid, state, payload in db.execute(
        "select id,state,payload from orders join receipts using(id)"
    ):
        status, levels = json.loads(payload)
        need(
            state == status
            and levels
            == [
                list(r)
                for r in db.execute(
                    "select price,shares,cost,fee from fills where id=? order by level",
                    (oid,),
                )
            ],
            "Recibos",
        )


def validate(stage, old):
    with closing(st.read_db(stage / st.DB)) as db, closing(st.read_db(old)) as good:
        need(st.verify(db)["mode"] == "PAUSE", "Modo do incidente")
        st.verify(good)

        def schema(c):
            return set(
                c.execute(
                    "select type,name,sql from sqlite_schema where sql is not null"
                )
            )

        current, previous = schema(db), schema(good)
        need(
            previous <= current
            and {(a, b) for a, b, _ in current - previous}
            == {("index", "expert_review"), ("index", "expert_valid")},
            "Esquema",
        )
        need(
            not db.execute(
                "select 1 from sqlite_schema where name='emergency_guard'"
            ).fetchone(),
            "Já migrado",
        )
        for table in FIN:
            need(rows(db, table) == rows(good, table), "Financeiro " + table)
        semantic(db)
        return {t: rows(db, t) for t in COUNTS if t != "control"}, db.execute(
            "select config from control"
        ).fetchone()


def migrate(stage, expected):
    script = """
import sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from practice import risk
from practice.ledger import Ledger
s=Ledger(Path(sys.argv[2]))
if sys.argv[3]=="kill":
    risk.command(s,"KILL",origin="C2 · reintegração offline autorizada")
else:
    s.recover()
r=s.gate.inspect()
if r["fault"] or r["publishing"] or not all(r[k] for k in ("blocked","persisted","recorded")):
    raise RuntimeError("C1")
with s.tx(False) as db:
    if tuple(db.execute("select mode,ticket from control,emergency_guard").fetchone())!=("KILL",r["incident"]):
        raise RuntimeError("Vínculo C1")
"""
    for mode in ("kill", "recover", "recover"):
        subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-S",
                "-c",
                script,
                str(BASE),
                str(stage / st.DB),
                mode,
            ],
            check=True,
            timeout=120,
            close_fds=True,
        )
    tables, config = expected
    with closing(st.read_db(stage / st.DB)) as db:
        need(
            st.verify(db)["mode"] == "KILL"
            and db.execute("select config from control").fetchone() == config,
            "Configuração",
        )
        for t, v in tables.items():
            need(
                rows(db, t, COUNTS[t] if t == "events" else None) == v, "Histórico " + t
            )
    result = st.check(stage, "backup", st.policy(stage))
    need(result["status"] == "OK", "Backup de migração")
    for name in MARKERS:
        regular(stage / name)
    need(
        not st.size(stage / (st.DB + "-wal"))
        and not st.size(stage / (st.DB + "-journal")),
        "WAL pendente",
    )
    st.sync(stage / st.DB)
    return st.digest(stage / st.DB)


def publish(root, stage, post):
    need(
        not maintenance.blocked(root) and (root / "disabled").is_file(),
        "Estado alterado",
    )
    regular(root / st.DB)
    need(
        st.digest(root / st.DB) == ORIGINAL and st.digest(stage / st.DB) == post,
        "Hash pré-publicação",
    )
    need(not list(root.glob("practice.sqlite.emergency*")), "Controle C1 existente")
    st.private(
        root / st.MAINT, dict(stage=stage.name, original=ORIGINAL, migrated=post)
    )
    # Interruptions from here leave disabled + maintenance, never an implicit retry.
    for name in MARKERS:
        copy_new(stage / name, root / name)
    os.replace(stage / st.DB, root / st.DB)
    st.sync(root)
    st.sync(stage)
    need(
        st.digest(root / st.DB) == post
        and st.check(root, "full", st.policy(root))["status"] == "OK",
        "Publicação",
    )
    for name in MARKERS:
        need(st.digest(root / name) == st.digest(stage / name), "Controle C1")
    need((root / "disabled").is_file(), "Parada")
    (root / st.MAINT).unlink()
    st.sync(root)


def run(home, authorize=None):
    os.umask(0o077)
    root = home / ".poly-practice"
    orig = root / st.DB
    old = root / OLD
    other = home / "backup-poly-antes-631-1797954073497841311" / st.DB
    cand = home / "recuperacao-631-wlerld8d" / st.DB
    need(
        not root.is_symlink() and (root / "disabled").is_file(),
        "Serviço deve estar parado",
    )
    with ExitStack() as locks:
        for name in ("supervisor.lock", "worker.lock"):
            f = locks.enter_context((root / name).open("a+b"))
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        need(
            not maintenance.blocked(root)
            and not list(root.glob("practice.sqlite.emergency*")),
            "Não é o perfil legado esperado",
        )
        sha = binary(orig, other, cand, old)
        if authorize is not None:
            need(sha == authorize, "Confirmação inválida")
        cfg, folder = access._profile(root)
        need(folder.parent == root and (root / cfg["profile"]).parent == root, "Perfil")
        auth = root / cfg["profile"] / "access.sqlite"
        regular(auth)
        need(not any(p.is_symlink() for p in root.rglob("*")), "Link no perfil")
        required = (
            sum(st.size(p) for p in root.rglob("*") if p.is_file())
            + 3 * st.size(cand)
            + 1024 * st.MIB
        )
        need(shutil.disk_usage(home).free > required, "Espaço livre")
        with tempfile.TemporaryDirectory(dir=home) as scratch:
            stage = Path(scratch)
            if authorize is not None:
                stage = Path(tempfile.mkdtemp(prefix="C2-offline-", dir=home))
                print("Evidência privada", stage, flush=True)
                archive = stage / "original"
                shutil.copytree(root, archive)
                for p in archive.rglob("*"):
                    st.sync(p)
                    if p.is_file():
                        need(
                            st.digest(p) == st.digest(root / p.relative_to(archive)),
                            "Arquivo alterado",
                        )
                st.sync(archive)
                st.sync(stage)
                st.sync(home)
            copy_new(cand, stage / st.DB)
            copy_new(old, stage / OLD)
            copy_new(auth, stage / "access.sqlite")
            access._strict_server(folder, cfg["address"])
            with closing(st.read_db(stage / "access.sqlite")) as db:
                need(
                    db.execute("pragma integrity_check").fetchall() == [("ok",)]
                    and not db.execute("pragma foreign_key_check").fetchone(),
                    "Autenticação",
                )
            expected = validate(stage, stage / OLD)
            print("SHA-256 candidato", sha)
            if authorize is None:
                return
            post = migrate(stage, expected)
            need(binary(orig, other, cand, old) == sha, "Entrada alterada")
            st.private(
                stage / "transition.json",
                dict(original=ORIGINAL, candidate=sha, old=st.digest(old), post=post),
            )
            publish(root, stage, post)
            print("KILL · serviço parado · SHA-256 migrado", post)


if __name__ == "__main__":
    if sys.argv[1:] == ["verify"]:
        run(Path.home())
    elif sys.argv[1:] == ["install-kill"]:
        run(
            Path.home(),
            input(
                "Para instalar em KILL confirme o SHA-256 do candidato verificado: "
            ).strip(),
        )
    else:
        raise SystemExit("verify | install-kill")
