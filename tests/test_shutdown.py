"""C2-S1. Service boundary tests in a private temporary HOME only."""

import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing

from practice import access, risk, storage
from practice.ledger import Ledger
from tests.test_server import Browser

BASE = Path(__file__).resolve().parents[1]
TABLES = "orders fills receipts results sales lab_orders specialist_samples".split()


def wait(fn, seconds=15):
    limit = time.monotonic() + seconds
    while time.monotonic() < limit:
        if fn():
            return
        time.sleep(0.05)
    raise TimeoutError("pré-condição do ensaio")


def seed(root, mode, large):
    path = root / storage.DB
    s = Ledger(path)
    with s.tx() as db:
        db.execute(
            "insert into orders(id,asset,start,cid,side,token,budget,cap,created,state) values('seed','btc',300,'fixture','UP','11',1000000,'.5',350,'FILLED')"
        )
        db.execute("insert into fills values('seed',0,'.5',1900000,950000,50000)")
        db.execute(
            """insert into receipts values('seed','["FILLED",[[".5",1900000,950000,50000]]]')"""
        )
        db.execute("insert into results values('seed',601,'DOWN',-1000000,'fixture')")
        db.executemany(
            "insert into specialist_samples values(?, 'btc',300,1,'fixture',350,'-',0.5,null,'{}')",
            ((str(i),) for i in range(1231)),
        )
        if large:
            db.execute("create table padding(data blob)")
            db.execute("insert into padding values(zeroblob(125700000))")
    risk.command(s, mode)
    return path


def audited(path, mode):
    with closing(storage.read_db(path)) as db:
        assert storage.verify(db)["mode"] == mode
        return {
            t: hashlib.sha256(
                repr(
                    db.execute("select * from " + t + " order by rowid").fetchall()
                ).encode()
            ).hexdigest()
            for t in TABLES
        }


def configure(work, port, fault):
    for name in ("practice/web.py", "service.py"):
        p = work / name
        p.write_text(p.read_text().replace("8501", str(port)))
    if fault in ("slow", "freeze", "overrun", "cli_wait", "backup", "checking"):
        p = work / "practice/storage.py"
        code = p.read_text()
        if fault in ("backup", "checking"):
            # Suspend after SQLite has actually begun its work.
            if fault == "backup":
                code = code.replace(
                    "    def progress(*_):",
                    """    def progress(*_):
        if _:
            (root/'injected').write_text(str(os.getpid()))
            time.sleep(120)""",
                )
            else:
                code = code.replace(
                    '        pragma = "integrity_check"',
                    '''        if level=="quick":
            def slow_query():
                (Path(folder)/'injected').write_text(str(os.getpid()))
                time.sleep(120)
                return 0
            db.set_progress_handler(slow_query,1)
        pragma = "integrity_check"''',
                )
                m = work / "practice/maintenance.py"
                m.write_text(
                    m.read_text().replace(
                        'self.due["backup"] = now + 5', 'self.due["quick"] = now + 1'
                    )
                )
        else:
            block = (
                "import signal; os.kill(os.getpid(),signal.SIGSTOP)"
                if fault == "freeze"
                else "time.sleep(%d)"
                % {"slow": 11, "overrun": 13, "cli_wait": 31}[fault]
            )
            code = code.replace(
                "    print(json.dumps(execute(",
                f"""    if kind=='full' and (Path(folder)/'disabled').exists():
        (Path(folder)/'injected').write_text(str(os.getpid()))
        {block}
    print(json.dumps(execute(""",
            )
        p.write_text(code)
    if fault == "drain":
        p = work / "practice/web.py"
        p.write_text(
            p.read_text().replace(
                "        s.server_close()",
                "        time.sleep(30)\n        s.server_close()",
            )
        )
    if fault in ("dns", "disconnect", "pause", "wsfreeze"):
        p = work / "run.py"
        p.write_text(
            p.read_text().replace(
                "    serve()",
                """    import socket,time
    def dns(*args,**kwargs):
        (Path.home()/"dns").touch()
        time.sleep(.35)
        raise socket.gaierror()
    socket.getaddrinfo=dns
    serve()""",
            )
        )
    if fault in ("disconnect", "wsfreeze"):
        p = work / "practice/ws_child.py"
        block = (
            "import signal; os.kill(os.getpid(),signal.SIGSTOP)"
            if fault == "wsfreeze"
            else "raise ConnectionResetError()"
        )
        # Transport receives only its normal allowlist. Inject no external network.
        p.write_text(
            p.read_text().replace(
                '    sys.path.append(cfg["packages"])',
                f"""    with open({str(work / "child")!r},"a") as out:
        print(os.getpid(),file=out)
    {block}
    sys.path.append(cfg["packages"])""",
            )
        )


def run_case(case, seconds=0, *, base=BASE, large=False, repeat=1):
    mode = (
        "PAUSE"
        if case in ("dns", "pause", "disconnect", "wsfreeze")
        else "STOP"
        if case == "stop"
        else "KILL"
    )
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        root = home / ".poly-practice"
        work = home / "copy"
        work.mkdir()
        shutil.copytree(
            base / "practice",
            work / "practice",
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        for name in ("service.py", "run.py", "server.sh"):
            shutil.copyfile(base / name, work / name)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        configure(work, port, case)
        pw = secrets.token_urlsafe(24)
        ca = access.provision(root, pw)
        profile = root / "stream"
        profile.mkdir()
        if case in ("disconnect", "wsfreeze"):
            (profile / "enabled").touch()
            (profile / "websockets").mkdir()
        (profile / "profile").write_text("trade multiplex")
        if case == "freeze":
            (root / "storage.json").write_text('{"timeout":5}')
        path = seed(root, mode, large)
        size = path.stat().st_size
        expected = audited(path, mode)
        marker = path.with_suffix(".sqlite.emergency")
        initial = marker.read_bytes()
        env = dict(
            os.environ,
            HOME=tmp,
            PATH=str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"],
        )
        log = root / "service.log"

        def cli(action):
            return subprocess.run(
                ["bash", "server.sh", action],
                env=env,
                cwd=work,
                capture_output=True,
                text=True,
                timeout=100,
            )

        def locked(name):
            with (root / name).open("a+b") as f:
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return True
            return False

        b = Browser(ca, port)
        results = []
        for cycle in range(repeat):
            start = time.monotonic()
            offset = log.stat().st_size if log.exists() else 0

            def logs():
                return log.read_bytes()[offset:].decode()

            try:
                assert cli("start").returncode == 0
                wait(lambda: "LISTENER_START" in logs())
                if not cycle:
                    assert b.login(pw)[0] == 303

                while True:
                    code, body, _ = b.request("/state")
                    assert code == 200 and json.loads(body)["mode"] == mode
                    if time.monotonic() - start >= seconds:
                        break
                    time.sleep(min(5, max(0.01, seconds - (time.monotonic() - start))))
                if case in ("backup", "checking"):
                    wait(lambda: (root / "injected").exists())
                if case in ("dns", "pause", "disconnect", "wsfreeze"):
                    wait(lambda: (home / "dns").exists())
                if case in ("disconnect", "wsfreeze"):
                    wait(lambda: (work / "child").exists())
                if case == "writer":

                    def hold():
                        with closing(sqlite3.connect(path)) as db:
                            db.execute("begin immediate")
                            held.set()
                            time.sleep(1.3)

                    held = threading.Event()
                    th = threading.Thread(target=hold)
                    th.start()
                    assert held.wait(4)
                with b.ctx.wrap_socket(
                    socket.create_connection(("127.0.0.1", port), timeout=5),
                    server_hostname="127.0.0.1",
                ) as sock:
                    sock.sendall(
                        (
                            "GET /state HTTP/1.1\r\nHost: 127.0.0.1:"
                            + str(port)
                            + "\r\nCookie: "
                            + b.cookie
                            + "\r\n"
                        ).encode()
                    )
                    partial = socket.create_connection(("127.0.0.1", port), timeout=3)
                    partial.sendall(b"\x16\x03")
                    partial.close()
                    at = time.monotonic()
                    proc = cli("stop")
                    elapsed = time.monotonic() - at
                if case == "writer":
                    th.join(3)
                assert not locked("worker.lock") and not locked("supervisor.lock")
                assert (
                    audited(path, mode) == expected and marker.read_bytes() == initial
                )
                lines = [
                    line
                    for line in logs().splitlines()
                    if any(
                        x in line
                        for x in (
                            "SHUTDOWN_",
                            "STOP_",
                            "SERVER_EXIT",
                            "STORAGE_",
                            "LISTENER_EXIT",
                            "VOLUNTARY_STOP",
                            "SUPERVISOR_EXIT",
                            "WORKER_START",
                            "S1 ",
                        )
                    )
                ]
                if base == BASE:
                    expected_failure = case in ("freeze", "drain")
                    status = logs()
                    if expected_failure:
                        assert (
                            proc.returncode != 0 and "STOP_INCOMPLETE code=70" in status
                        ), status[-1500:]
                        assert "STORAGE_EXIT OK" not in status and '"stacks":' in status
                        assert (
                            "SHUTDOWN_TIMEOUT listener_close"
                            if case == "drain"
                            else "STORAGE_EXIT TIMEOUT"
                        ) in status
                    else:
                        assert (
                            proc.returncode == 0 and "STORAGE_EXIT OK" in proc.stdout
                        ), status[-1500:]
                        assert (
                            "VOLUNTARY_STOP code=0" in status
                            and "STORAGE_EXIT OK" in status
                        )
                        assert not any(
                            x in status
                            for x in (
                                "SHUTDOWN_TIMEOUT",
                                "SHUTDOWN_FAILURE",
                                "STOP_TIMEOUT",
                                "HELPER_REAP",
                            )
                        )
                        if case in ("overrun", "cli_wait"):
                            assert "STOP_CHECK_WAIT" in status
                        if case in ("slow", "overrun", "cli_wait"):
                            assert (root / "injected").is_file()
                            assert (
                                elapsed
                                >= {"slow": 11, "overrun": 13, "cli_wait": 31}[case]
                            )
                        if case in ("backup", "checking"):
                            assert "STORAGE_CANCEL" in status
                        if case == "long":
                            assert "STORAGE_BACKUP OK" in status
                    phases = [
                        json.loads(row.split(" S1 ", 1)[1])
                        for row in lines
                        if " S1 " in row
                    ]
                    assert (
                        phases
                        and phases[0]["phase"] == "cancel_https"
                        and phases[0]["handlers"] > 0
                    )
                    if not expected_failure:
                        assert (
                            phases[-1]["last"] == "unlock"
                            and not phases[-1]["transports"]
                        )
                    pids = [item["storage"] for item in phases if item["storage"]]
                    pids.extend(
                        int(x) for x in re.findall(r"WORKER_START pid=(\d+)", status)
                    )
                    for f in (root / "injected", work / "child"):
                        if f.is_file():
                            pids.extend(map(int, f.read_text().split()))
                    for pid in set(pids):
                        try:
                            os.kill(pid, 0)
                        except ProcessLookupError:
                            continue
                        raise AssertionError(f"PID ainda ativo {pid}")
                assert not any(pw in line or b.cookie in line for line in lines)
                results.append(
                    dict(
                        mode=mode,
                        case=case,
                        size=size,
                        uptime=round(at - start, 3),
                        elapsed=round(elapsed, 3),
                        cli=proc.returncode,
                        integrity="ok",
                        unchanged=TABLES,
                        log=lines,
                    )
                )
            finally:
                if not (root / "disabled").exists():
                    cli("stop")
        return results


class ServiceShutdown(unittest.TestCase):
    def test_large_kill_reboot(self):
        run_case("kill", large=True, repeat=2)

    def test_stop_and_pause_with_dns(self):
        for case in ("stop", "dns"):
            with self.subTest(case=case):
                run_case(case)

    def test_writer(self):
        run_case("writer")

    def test_cancel_inflight(self):
        for case in ("backup", "checking"):
            with self.subTest(case=case):
                run_case(case)

    def test_disconnected_and_frozen_broker(self):
        for case in ("disconnect", "wsfreeze"):
            with self.subTest(case=case):
                run_case(case)

    def test_full_longer_than_both_old_deadlines(self):
        run_case("overrun", large=True)

    def test_checker_frozen(self):
        run_case("freeze")

    def test_drain_forced(self):
        run_case("drain")

    def test_late_refresh_cannot_reopen_database(self):
        from practice.lab import Lab
        from unittest.mock import Mock

        store = Mock()
        store.tx.return_value = closing(Mock())
        lab = Lab(store)
        with lab.refresh_tx(False):
            barrier = threading.Thread(target=lab.stop_refresh)
            barrier.start()
            wait(lambda: lab.refresh_closing)
            self.assertTrue(barrier.is_alive())
        barrier.join(1)
        self.assertFalse(barrier.is_alive())
        with self.assertRaises(RuntimeError), lab.refresh_tx():
            self.fail()
        store.tx.assert_called_once_with(False)

    def test_offline_copy_only(self):
        from tools.c2_stopped import summary

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = seed(root, "KILL", False)
            for name in ("supervisor.lock", "worker.lock", "disabled"):
                (root / name).touch()

            def hashes():
                return {x.name: storage.digest(x) for x in root.iterdir()}

            original = hashes()
            with self.assertRaises(ValueError):
                summary(root, "incorrect")
            first = summary(root, original[path.name])
            self.assertEqual(first, summary(root))
            self.assertEqual(hashes(), original)
            with (root / "worker.lock").open("rb") as held:
                fcntl.flock(held, fcntl.LOCK_EX)
                with self.assertRaises(BlockingIOError):
                    summary(root)
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("update specialist_samples set regime='changed'")
            self.assertNotEqual(first, summary(root))

    def test_completed_damage_not_discarded_on_drain(self):
        from practice.maintenance import Monitor
        from unittest.mock import Mock, patch

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            store = Ledger(seed(root, "KILL", False))
            monitor = Monitor(root, store, storage.policy(root))
            monitor.process = Mock()
            monitor.kind = "quick"
            with patch.object(
                storage, "collect", return_value=dict(source=True, status="CORRUPT")
            ):
                monitor.drain()
            self.assertTrue(monitor.tripped.is_set())
            self.assertTrue((root / storage.BLOCK).exists())
            self.assertTrue(store.gate.inspect()["blocked"])
            with self.assertRaises(sqlite3.DatabaseError):
                monitor.finish(Mock())
