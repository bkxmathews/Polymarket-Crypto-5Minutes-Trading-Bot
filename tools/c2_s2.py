"""Local S2 acceptance test. No profile argument, real credentials or network."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import resource
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from practice import engine, lab, ledger, maintenance, market, risk, storage
from tests.test_shutdown import seed, audited
from tests.samples import gamma

MIB = 1 << 20
mono = time.monotonic


def offline(event, args):
    if event in {
        "socket.connect",
        "socket.bind",
        "socket.getaddrinfo",
        "urllib.Request",
        "socket.sendto",
    }:
        raise RuntimeError("network prohibited")


def synthetic(url):
    if not url.startswith(market.GAMMA):
        raise OSError("no external labels")
    slug = url.split("/")[-1]
    start = int(slug.rsplit("-", 1)[1])
    return gamma() | dict(
        slug=slug,
        conditionId="0x" + hashlib.sha256(slug.encode()).hexdigest(),
        endDate=datetime.fromtimestamp(start + 300, timezone.utc).isoformat(),
        outcomePrices=["0.495", "0.505"],
        volumeNum=5000,
    )


def book(m, side):
    now = engine.time.time()
    bid, ask = ("0.50", "0.51") if side == "UP" else ("0.49", "0.50")
    return market.book(
        m,
        side,
        dict(
            market=m.cid,
            asset_id=m.token(side),
            timestamp=int(now * 1000),
            tick_size=".01",
            min_order_size="5",
            asks=[dict(price=ask, size="30")],
            bids=[dict(price=bid, size="30")],
        ),
        now=now,
    )


def metrics(pid):
    """May be restricted in Termux. Never require netlink or root."""
    row = {}
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            key, _, value = line.partition(":")
            if key in ("VmRSS", "Threads", "VmSwap"):
                row[key] = int(value.split()[0])
        row["fd"] = len(os.listdir(f"/proc/{pid}/fd"))
    except OSError:
        pass
    return row


def writer_test(store):
    """A series of small writer transactions and one waiting Ledger caller."""
    holding, go = threading.Event(), threading.Event()

    def writer():
        for i in range(140):
            with store.tx() as db:
                ledger.event(db, "SYNTHETIC", "short")
                if not i:
                    holding.set()
                    assert go.wait(5)
                time.sleep(0.04)

    with ThreadPoolExecutor(1) as pool:
        job = pool.submit(writer)
        assert holding.wait(3)
        t = mono()
        go.set()
        try:
            with store.tx() as db:
                ledger.event(db, "CONTENDER", "single")
            result = "ok"
        except sqlite3.Error as error:
            result = getattr(error, "sqlite_errorcode", "unknown")
        elapsed = mono() - t
        job.result(45)
    with store.tx(False) as db:
        assert (
            db.execute("select count(*) from events where kind='SYNTHETIC'").fetchone()[
                0
            ]
            == 140
        )
        assert db.execute(
            "select count(*) from events where kind='CONTENDER'"
        ).fetchone()[0] == int(result == "ok")
    return dict(result=result, seconds=round(elapsed, 4))


def cpu():
    c = resource.getrusage(resource.RUSAGE_CHILDREN)
    return time.process_time() + c.ru_utime + c.ru_stime


def exercise(root, repeat):
    # The historical size in pages, with inert payload. No historical data.
    path = seed(root, "PAUSE", False)
    s = ledger.Ledger(path)
    risk.command(s, "SAVE", dict(risk.DEFAULT, assets=list(market.ASSETS)))
    with s.tx() as db:
        db.executemany(
            "insert into specialist_samples values(?, 'btc',300,1,'fixture',350,'-',0.5,null,'{}')",
            ((str(i),) for i in range(1231, 7087)),
        )
        db.executemany(
            "insert into decisions(at,asset,data) values(?,?,?)",
            (
                (i, "btc", json.dumps({"signal": "ABSTER", "padding": "x" * 2950}))
                for i in range(49500)
            ),
        )
        page = db.execute("pragma page_size").fetchone()[0]
        n = 252817408 // page - db.execute("pragma page_count").fetchone()[0]
        assert n > 1
        db.execute(
            "insert into events(at,kind,detail) values(1,'PAD',zeroblob(?))",
            ((n - 1) * (page - 4),),
        )
    size = path.stat().st_size
    assert abs(size - 252817408) < MIB

    def sample_hash():
        with closing(storage.read_db(path)) as c:
            records = c.execute(
                "select * from specialist_samples where version='fixture' order by rowid"
            )
            return hashlib.sha256(repr(records.fetchall()).encode()).digest()

    before = audited(path, "PAUSE")
    prior = sample_hash()
    cfg = storage.policy(root)
    m = maintenance.Monitor(root, s, cfg)
    for k in m.due:
        m.due[k] = float("inf")
    audit = getattr(s, "audit", None)
    if audit:
        audit.start()
        m.next_anchor = 0
    e = engine.Engine(s)
    assert not e.lab.connect
    e.next_reference = {a: float("inf") for a in market.ASSETS}
    e.label_check = float("inf")
    peak, active, children = {}, Counter(), []
    checks = []
    wal = Path(str(path) + "-wal")
    samples = 0
    initial = metrics(os.getpid())
    start, begin = mono(), cpu()
    anchor_state = None
    try:
        m.tick()
        if audit:
            anchor_state = m.anchor is not None and not m.anchor.in_transaction
            assert anchor_state
        writer = writer_test(s)
        cycles = 0
        # Controlled 5s samples at 30..275s. Only synthetic market time
        # changes. Driver, diagnostic and monitor timeouts use real clocks.
        simulated = SimpleNamespace(
            time=lambda: 1800000000 + (cycles // 50) * 300 + 30 + cycles % 50 * 5,
            monotonic=mono,
            perf_counter_ns=time.perf_counter_ns,
            sleep=time.sleep,
        )
        with (
            patch.object(engine, "time", simulated),
            patch.object(lab, "time", simulated),
            patch.object(engine, "get", synthetic),
            patch.object(engine, "book", book),
            ThreadPoolExecutor(6) as pool,
            ThreadPoolExecutor(6) as books,
        ):
            e.workers, e.books = pool, books
            for kind in ("full", "backup", "quick") * repeat:
                m.due[kind] = mono()
                m.tick()
                m.due[kind] = float("inf")
                proc = m.process
                assert proc and m.kind == kind
                children.append(proc)
                t = mono()
                while proc.poll() is None:
                    e.cycle()
                    cycles += 1
                    if proc.poll() is None:
                        active[kind] += 1
                        a, b = metrics(os.getpid()), metrics(proc.pid)
                        for key in a.keys() & b.keys():
                            peak[key] = max(peak.get(key, 0), a[key] + b[key])
                        samples += 1
                    peak["wal_bytes"] = max(peak.get("wal_bytes", 0), storage.size(wal))
                    assert mono() - t < cfg["timeout"]
                m.tick()
                assert not m.tripped.is_set() and m.process is None
                result = m.report[kind]
                assert proc.returncode == 0 and result["status"] == "OK"
                checks.append(
                    dict(
                        kind=kind,
                        status=result["status"],
                        seconds=result["elapsed"],
                        cpu=result["cpu"],
                        wal=result["wal"],
                    )
                )
        assert active["backup"] and active["full"], "no overlap observed"
    finally:
        m.drain()
        e.lab.cancel_streams()
        e.lab.stop_refresh()
        if audit:
            stats = audit.stop()
    end = mono() - start
    usage = cpu() - begin
    assert not s.gate.status()["blocked"]
    with closing(storage.read_db(path)) as db:
        decisions = db.execute("select count(*) from decisions").fetchone()[0]
        errors = db.execute(
            "select count(*) from events where kind in ('LAB_VETO','F6_VETO')"
        ).fetchone()[0]
        assets = len(
            json.loads(db.execute("select config from control").fetchone()[0])["assets"]
        )
        assert (
            db.execute("select max(id) from decisions").fetchone()[0]
            == 49500 + assets * cycles
        )
        assert not errors
        observed = {
            a
            for a, data in db.execute(
                "select asset,data from decisions where id>49500 order by id desc limit 140"
            )
            if json.loads(data).get("online")
        }
        assert observed == set(market.ASSETS), observed
    assert prior == sample_hash()
    after = audited(path, "PAUSE")
    # New non-financial specialist observations are allowed.
    for k in before.keys() - {"specialist_samples"}:
        assert before[k] == after[k]
    with closing(storage.read_db(path)) as db:
        assert (
            db.execute(
                "select count(*) from specialist_samples where version='fixture'"
            ).fetchone()[0]
            == 7087
        )
    generations = list((root / "backups").glob("[0-9]*-*"))
    assert len(generations) == min(repeat, cfg["generations"])
    for folder in generations:
        storage.manifest(folder)
        storage.inspect(folder / storage.DB)
    assert all(p.poll() is not None for p in children)
    if audit:
        assert not (
            stats["failed"] or stats["dropped"] or stats["queued"] or stats["active"]
        )
        assert writer["result"] == "ok"
    return dict(
        synthetic=True,
        python=sys.version.split()[0],
        sqlite=sqlite3.sqlite_version,
        phase="S2" if audit else "control",
        initial_bytes=size,
        elapsed_s=round(end, 4),
        cpu_parent_children_s=round(usage, 4),
        checks=checks,
        writer=writer,
        timings=s.timings(),
        anchor=anchor_state,
        cycles=cycles,
        assets=assets,
        overlap_cycles=active,
        children_reaped=len(children),
        process_samples=samples,
        process_before=initial,
        aggregate_peaks=peak,
        process_after=metrics(os.getpid()),
        journal=stats if audit else None,
        decisions=decisions,
        vetoes=errors,
        diagnostic_bytes=sum(p.stat().st_size for p in root.glob("s2-*.jsonl*")),
        generations=len(generations),
        final_bytes=path.stat().st_size,
        integrity="ok",
        foreign_keys="ok",
        financial_tables_identical=6,
    )


if __name__ == "__main__":
    if not __debug__ or not sys.flags.isolated or not sys.flags.no_site:
        raise SystemExit("python -I -B -S tools/c2_s2.py")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repeat", type=int, choices=range(1, 9), default=2)
    options = ap.parse_args()
    sys.addaudithook(offline)
    os.umask(0o077)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        if shutil.disk_usage(root).free < 3800 * MIB:
            raise SystemExit("Reserva para ensaio descartável insuficiente")
        os.environ["HOME"] = str(root)
        print(json.dumps(exercise(root, options.repeat)))
