"""C2 synthetic loopback only. Run from project root with optional websockets."""

import json
import os
import secrets
import socket
import ssl
import sqlite3
import time
import threading
import sys
import tempfile
import resource
import subprocess
from contextlib import contextmanager
import logging
from contextlib import closing
from collections import Counter
from pathlib import Path
from dataclasses import replace
from unittest.mock import patch

sys.path.insert(0, str(Path.cwd()))
from practice import access, web, engine, feeds, stream, risk
from practice.ledger import Ledger, event
from tests.samples import m
from tests.test_server import Browser

sys.path.append(
    sys.argv[5] if len(sys.argv) == 6 else str(Path.home() / ".poly-practice/stream")
)
import websockets
from websockets.sync.server import serve
from practice.transport import Broker

if not __debug__:
    raise RuntimeError("assertions required")
mono = time.monotonic
logging.getLogger("websockets").setLevel(logging.CRITICAL)
mode = sys.argv[1]
seconds = int(sys.argv[2])
assert mode in ("race", "backup")
race = mode == "race"
C = Counter()


def spawn(f, *args):
    t = threading.Thread(target=f, args=args, daemon=True)
    t.start()
    return t


def check(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        assert db.execute("pragma integrity_check").fetchall() == [("ok",)]
        assert not db.execute("pragma foreign_key_check").fetchall()
        assert db.execute("select mode from control").fetchone() == ("PAUSE",)


def fixture(folder):
    # A deliberately abrupt sync TLS peer must never share descriptors with
    # the system under test, even in the disposable profile.
    assets = tuple(sorted(feeds.ASSETS))
    finished = threading.Event()
    ids = Counter()

    def origin(ws):
        trade = ws.request.path == "/spot"
        C["spot_sessions" if trade else "market_sessions"] += 1
        if not trade:
            ws.recv(timeout=2)
        try:
            for _ in range(110 if race else 100000):
                if finished.is_set():
                    break
                t = int(time.time() * 1000)
                if trade:
                    for a in assets:
                        ids[a] += 1
                        ws.send(
                            json.dumps(
                                dict(
                                    stream=a + "usdt@trade",
                                    data=dict(
                                        e="trade",
                                        m=False,
                                        T=t,
                                        E=t,
                                        t=ids[a],
                                        s=a.upper() + "USDT",
                                        p="25.31",
                                        q="2.3",
                                    ),
                                )
                            )
                        )
                        C["sent"] += 1
                else:
                    ws.send(
                        json.dumps(
                            dict(
                                market=m.cid,
                                event_type="book",
                                asset_id=m.up,
                                timestamp=t,
                            )
                        )
                    )
                time.sleep(0.025 if not race else 0.004)
            if race and C["spot_sessions" if trade else "market_sessions"] % 2 == 0:
                ws.socket.shutdown(socket.SHUT_RDWR)
        except Exception as exc:
            C["peer_" + type(exc).__name__] += 1

    peer = serve(
        origin,
        "127.0.0.1",
        0,
        ssl=access._strict_server(folder, "127.0.0.1"),
        close_timeout=1,
    )
    sp = spawn(peer.serve_forever)

    print(peer.socket.getsockname()[1], flush=True)
    sys.stdin.buffer.read(1)
    finished.set()
    peer.shutdown()
    sp.join(3)
    print(json.dumps(C), flush=True)


@contextmanager
def publisher(folder):
    with subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-S",
            "-B",
            str(Path(__file__).resolve()),
            mode,
            str(seconds),
            "fixture",
            str(folder),
            str(Path(websockets.__file__).resolve().parents[1]),
        ],
        close_fds=True,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as peer:
        try:
            port = int(peer.stdout.readline())
            yield port
        finally:
            try:
                output, _ = peer.communicate("x", timeout=5)
            except subprocess.TimeoutExpired:
                peer.kill()
                peer.communicate()
                raise
            if peer.returncode == 0:
                C.update(json.loads(output))


def run(root, ca, port, pw):
    ctx = ssl.create_default_context(cafile=str(ca))
    ctx.verify_flags |= ssl.VERIFY_X509_STRICT
    base = root / "practice.sqlite"
    store = Ledger(base)
    assets = tuple(sorted(feeds.ASSETS))
    risk.command(store, "SAVE", dict(assets=list(assets)))
    risk.command(store, "PAUSE")
    if not race:
        with store.tx() as db:
            db.execute("create table fixture(d blob)")
            db.execute("insert into fixture values(zeroblob(125700000))")
    check(base)
    size = base.stat().st_size
    finished = threading.Event()
    broker = Broker(
        Path(websockets.__file__).resolve().parents[1],
        loopback=(port, ca),
    )
    redirect = broker

    def sync(hub, stop):
        while not stop.is_set():
            with hub.lock:
                for _ in range(4):
                    hub.clock.add(time.time(), time.time() - 0.01, 0.02, mono())
            stop.wait(10)

    (root / "storage.json").write_text(json.dumps(dict(backup=70, full=300, quick=150)))

    def offline(*args):
        raise TimeoutError()

    (root / "stream").mkdir()
    (root / "stream" / "profile").write_text("trade multiplex")
    with (
        patch.object(stream, "optional_connector", lambda: redirect),
        patch.object(engine, "get", offline),
        patch.object(engine.underlying, "previous", offline),
        patch.object(feeds.Hub, "synchronize", sync),
        patch.object(feeds.Hub, "poll", lambda *a: None),
    ):
        rt = web.Runtime(web.start_server(root, 0))
        srv = rt.server
        b = Browser(ca, rt.address[1])
        assert b.login(pw)[0] == 303
        hub = srv.hub
        router = stream.Router(redirect)
        tape = stream.Tape(replace(m, start=int(time.time()) - 1))
        router.update([tape])
        until = mono() + 4
        while not hub.connected and mono() < until:
            time.sleep(0.02)
        assert hub.connected
        lat = []
        wal = []
        backups = []
        req = []
        resources = []

        def writer():
            while not finished.is_set():
                t = mono()
                with srv.store.tx() as db:
                    event(db, "TEST", "disposable")
                lat.append((mono() - t) * 1000)
                windows.append(
                    (
                        srv.store.monitor.kind if srv.store.monitor.process else "idle",
                        lat[-1],
                    )
                )
                finished.wait(0.012)

        def page():
            while not finished.is_set():
                try:
                    t = mono()
                    code, body, _ = b.request("/state")
                    if code == 200 and json.loads(body)["mode"] == "PAUSE":
                        req.append((mono() - t) * 1000)
                    else:
                        C["page_other"] += 1
                except Exception as exc:
                    C["page_" + type(exc).__name__] += 1
                finished.wait(0.008 if race else 0.085)

        def periodic():
            while not finished.is_set():
                try:
                    check(base)
                    C["checks"] += 1
                except Exception as exc:
                    C["check_" + type(exc).__name__] += 1
                finished.wait(0.4 if race else 2.5)

        def hold():
            while not finished.wait(0.25):
                with srv.store.tx() as db:
                    event(db, "HOLD", "disposable")
                    time.sleep(0.06)
                    C["holds"] += 1

        def keep():
            sock = ctx.wrap_socket(
                socket.create_connection(rt.address, timeout=3),
                server_hostname="127.0.0.1",
            )
            sock.sendall(b"GET /state HTTP/1.0\r\n")
            return sock

        def measure():
            while not finished.wait(0.2):
                if not race:
                    wall = time.time()
                    C["samples"] += 1
                    ready = sum(hub.snapshot(a, wall)["usable"] for a in assets)
                    C["ready_all"] += int(ready == len(assets))
                    if mono() - start > 62:
                        C["mature_samples"] += 1
                        C["mature_all"] += int(ready == len(assets))
                try:
                    wal.append(Path(str(base) + "-wal").stat().st_size)
                except FileNotFoundError:
                    pass
                sample = [0, 0, 0]
                with broker.lock:
                    pids = [os.getpid()] + [
                        c.process.pid for c in broker.sessions.values()
                    ]
                aux = srv.store.monitor.process
                if aux:
                    pids.append(aux.pid)
                    if not race and srv.store.monitor.kind == "backup":
                        C["backup_samples"] += 1
                        C["backup_ready"] += int(ready == len(assets))
                for pid in pids:
                    proc = Path(f"/proc/{pid}")
                    try:
                        sample[0] += len(list((proc / "task").iterdir()))
                        sample[1] += len(list((proc / "fd").iterdir()))
                        sample[2] += int(
                            (proc / "statm").read_text().split()[1]
                        ) * os.sysconf("SC_PAGE_SIZE")
                    except (OSError, ValueError, IndexError):
                        C["sampling_error"] += 1
                resources.append(sample)

        def children_cpu():
            r = resource.getrusage(resource.RUSAGE_CHILDREN)
            return r.ru_utime + r.ru_stime

        start = mono()
        cpu = time.process_time()
        before = children_cpu()
        windows = []
        last_report = 0
        threads = [
            spawn(f)
            for f in [writer, periodic, measure, hold, page]
            + ([page, page] if race else [])
        ]
        next_repair = seconds / 5
        while mono() - start < seconds:
            if race and C["rebind"] < 3 and mono() - start >= next_repair:
                with keep():
                    rt.repair.set()
                    rt.tick()
                next_repair += seconds / 5
                C["rebind"] += 1
            else:
                rt.tick()
            r = srv.store.monitor.report.get("backup")
            if r and r not in backups:
                backups.append(r)
            if rt.server.store.monitor.tripped.is_set():
                raise RuntimeError(srv.store.monitor.report)
            if mono() - start > last_report + 30:
                last_report = mono() - start
                print(
                    round(last_report),
                    C["checks"],
                    C["samples"],
                    C["mature_all"],
                    len(backups),
                    file=sys.stderr,
                    flush=True,
                )
            finished.wait(0.1)
        elapsed = mono() - start
        cpu = time.process_time() - cpu
        with hub.lock:
            C["accepted"] = sum(s.stats["accepted"] for s in hub.series.values())
            C["peak_queue"] = hub.high_water
            C["received"] = sum(s.stats["received"] for s in hub.series.values())
            C["rejected"] = sum(sum(s.rejected.values()) for s in hub.series.values())
            C["assets_seen"] = sum(s.stats["accepted"] > 0 for s in hub.series.values())
            C["ws_errors"] = sum(hub.errors.values())
        C["book_seen"] = int(bool(tape.last or router.received))
        C["router_failures"] = router.failures
        finished.set()
        for th in threads:
            th.join(8)
            assert not th.is_alive()
        with keep():
            with rt.server.guard:
                C["active_on_stop"] = len(rt.server.active)
            router.update([])
            rt.close("disposable")
        router.update([])
        check(base)
        with closing(sqlite3.connect(base)) as db:
            assert db.execute(
                "select count(*) from events where kind='TEST'"
            ).fetchone()[0] == len(lat)
            assert not db.execute("select 1 from orders").fetchone()
        assert (
            broker.stats["spawned"] == broker.stats["reaped"]
            and not broker.status()["children"]
        )
        assert (
            C["assets_seen"] == 7
            and C["book_seen"]
            and C["checks"]
            and C["active_on_stop"]
        )
        assert not any(k.startswith("check_") for k in C)
        assert len(lat) > 0 and C["holds"] and req
        if seconds >= 10:
            assert backups and all(b["status"] == "OK" for b in backups)
        return dict(
            aggregate_cpu=round(cpu + children_cpu() - before, 3),
            writer_by_job={
                k: dict(
                    n=sum(a == k for a, v in windows),
                    ms=feeds.percentiles([v for a, v in windows if a == k]),
                )
                for k in set(a for a, v in windows)
            },
            ipc=broker.status(),
            backup_bytes=sum(
                p.stat().st_size for p in (root / "backups").glob("*/practice.sqlite")
            ),
            end_bytes=base.stat().st_size,
            storage=srv.store.monitor.report,
            profile=mode,
            python=sys.version.split()[0],
            openssl=ssl.OPENSSL_VERSION,
            sqlite=sqlite3.sqlite_version,
            websockets=websockets.__version__,
            elapsed=round(elapsed, 3),
            cpu=round(cpu, 3),
            rss_max_mib=round(max(r[2] for r in resources) / 2**20, 2),
            fds_peak=max(r[1] for r in resources),
            threads_peak=max(r[0] for r in resources),
            size=size,
            wal_peak=max(wal, default=0),
            write_n=len(lat),
            writer_ms=feeds.percentiles(lat),
            https_n=len(req),
            https_ms=feeds.percentiles(req),
            backups=backups,
            counts=C,
            final="ok",
        )


if len(sys.argv) == 6 and sys.argv[3] == "fixture":
    fixture(Path(sys.argv[4]))
else:
    with tempfile.TemporaryDirectory() as d:
        home = Path(d)
        password = secrets.token_urlsafe(24)
        authority = access.provision(home, password)
        with publisher(authority.parent) as endpoint:
            result = run(home, authority, endpoint, password)
        assert C["sent"] and C["market_sessions"]
        print(json.dumps(result, sort_keys=True))
