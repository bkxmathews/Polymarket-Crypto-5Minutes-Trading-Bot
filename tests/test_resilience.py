"""Real sockets, disposable profiles, no installed service or financial credentials."""

import os
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from decimal import Decimal

from practice import health
from practice.access import provision
from practice.engine import Engine
from practice.ledger import Intent, UNIT, row
from practice.risk import DEFAULT, command
from practice.web import Runtime, start_server
from tests.samples import m, depth, gamma
from tests.test_server import Browser


def eventually(fn, timeout=5):
    deadline = time.monotonic() + timeout
    while not fn():
        if time.monotonic() > deadline:
            raise AssertionError("Sem progresso dentro do prazo")
        time.sleep(0.04)


class Live(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.pw = secrets.token_urlsafe(22)
        self.ca = provision(self.root, self.pw)
        for target in (
            "practice.engine.get",
            "practice.engine.Engine.observe",
            "practice.engine.Engine.resolve",
        ):
            mock = patch(
                target, side_effect=TimeoutError if target.endswith("get") else None
            )
            mock.start()
            self.addCleanup(mock.stop)
        self.rt = Runtime(start_server(self.root, 0))
        self.addCleanup(lambda: self.rt.close("test"))
        self.port = self.rt.address[1]
        self.probe = health.Probe(self.root, self.rt.server.access, self.port)
        self.browser = Browser(self.ca, self.port)

    def test_private_probe(self):
        self.assertEqual(self.browser.request("/health")[0], 403)
        self.assertEqual(
            self.browser.request("/health", **{"X-Practice-Probe": "bad"})[0], 403
        )
        self.assertEqual(self.probe.ctx.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(self.probe.ctx.verify_flags & ssl.VERIFY_X509_STRICT)
        self.assertTrue(self.probe.ctx.check_hostname)
        self.assertEqual((self.root / "health.key").stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.probe.check()["pid"], os.getpid())
        self.probe.secret = os.urandom(32)
        with self.assertRaises(ConnectionError):
            self.probe.check()
        self.assertNotIn(self.pw, (self.root / "service.log").read_text())

    def test_closed_port_live_run_and_wifi_return(self):
        self.assertEqual(self.browser.login(self.pw)[0], 303)
        old = self.rt.server
        command(old.store, "RUN")
        old.wake.set()
        eventually(lambda: old.pulse.snapshot()["mode"] == "RUN")
        old.socket.close()
        with self.assertRaises(OSError):
            self.probe.check()
        with patch("practice.health.local_ip", return_value=False):
            self.rt.tick()
        self.assertTrue(self.rt.offline)
        self.assertTrue(old.worker.is_alive())
        old.wake.set()
        last = old.pulse.beats["engine"][0]
        eventually(lambda: old.pulse.beats["engine"][0] > last)
        self.rt.retry = 0
        self.rt.tick()
        report = self.probe.check()
        self.assertEqual(report["mode"], "RUN")
        self.assertEqual(report["generation"], 2)
        self.assertIs(self.rt.server.worker, old.worker)
        self.assertEqual(self.browser.request("/state")[0], 200)
        with self.assertRaises(RuntimeError):
            start_server(self.root, 0)
        with old.store.tx(False) as db:
            self.assertEqual(
                db.execute("select count(*) from sessions").fetchone()[0], 1
            )

    def test_saturation_slow_tls_and_drain(self):
        s = self.rt.server
        clients = []
        try:
            for i in range(16):
                clients.append(socket.create_connection(self.rt.address, timeout=2))
            eventually(lambda: len(s.active) == 16)
            with self.assertRaises(OSError):
                self.probe.check()
            self.rt.repair.set()
            self.rt.tick()
            self.assertFalse(s.active)
            self.assertEqual(self.probe.check()["generation"], 2)
        finally:
            for sock in clients:
                sock.close()

    def test_tls_handshake_deadline(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            sock.listen()
            self.probe.port = sock.getsockname()[1]
            started = time.monotonic()
            with self.assertRaises(OSError):
                self.probe.check(0.2)
            self.assertLess(time.monotonic() - started, 1.5)

    def test_outage_not_an_engine_stall(self):
        s = self.rt.server
        command(s.store, "PAUSE")
        s.wake.set()
        eventually(lambda: s.pulse.snapshot()["mode"] == "PAUSE")
        state = self.probe.check()
        self.assertEqual(state["beats"]["market:btc"]["state"], "EXTERNAL_ERROR")
        self.assertNotIn("lab:btc", state["beats"])
        watch = health.Watch()
        for tick in range(15):
            self.assertEqual(watch.evaluate(tick * 5, True, state), "OK")
        engine = Engine(s.store)
        engine.pulse = s.pulse
        with patch("practice.engine.get", side_effect=ValueError("Mercado fechado")):
            engine.scan("btc", "PAUSE", DEFAULT, 1)
        self.assertEqual(
            self.probe.check()["beats"]["market:btc"]["state"], "NO_MARKET"
        )

    def test_lab_and_market_progress(self):
        srv = self.rt.server
        engine = Engine(srv.store)
        engine.pulse = srv.pulse
        engine.lab.connect = None
        with (
            patch(
                "practice.engine.get",
                return_value=gamma() | {"outcomePrices": [".5", ".5"]},
            ),
            patch(
                "practice.engine.book", side_effect=lambda m, s: depth(s, 50, now=350)
            ),
            patch("time.time", return_value=350),
        ):
            engine.scan("btc", "PAUSE", DEFAULT, 0)
        eventually(lambda: "interface" in srv.pulse.snapshot()["beats"])
        state = self.probe.check()["beats"]
        self.assertEqual(state["lab:btc"]["state"], "COMPLETED")
        self.assertEqual(state["market:btc"]["state"], "ONLINE")
        self.assertIn("interface", state)
        self.assertIn("https", state)

    def test_pending_fill_and_kill(self):
        s = self.rt.server
        command(s.store, "RUN")
        oid = s.store.reserve(Intent(m, "UP", "11", UNIT, Decimal(".51"), 350, 1), 350)
        s.store.ack(oid)
        self.assertEqual(s.store.match(oid, depth(), 350, True), "UNKNOWN")
        self.rt.repair.set()
        self.rt.tick()
        with s.store.tx(False) as db:
            self.assertEqual(row(db, oid)["state"], "UNKNOWN")
        for expected in ("PAUSE", "KILL"):
            self.rt.close("restart")
            self.rt = Runtime(start_server(self.root, self.port))
            self.assertEqual(self.probe.check()["mode"], expected)
            with s.store.tx(False) as db:
                self.assertEqual(row(db, oid)["state"], "FILLED")
                self.assertEqual(
                    db.execute("select count(*) from fills").fetchone()[0], 1
                )
                self.assertEqual(
                    db.execute("pragma integrity_check").fetchone()[0], "ok"
                )
            command(s.store, "KILL")


class Policy(unittest.TestCase):
    def test_limits_suspend_and_recovery(self):
        watch = health.Watch()
        self.assertEqual(
            [watch.evaluate(t, True, None) for t in range(6)],
            ["FAILED", "FAILED", "REBIND", "FAILED", "FAILED", "RESTART"],
        )
        self.assertEqual(watch.evaluate(500, True, None), "RESUME")
        for i in range(501, 510):
            self.assertEqual(watch.evaluate(i, False, None), "OFFLINE")
        self.assertEqual(watch.evaluate(510, True, None), "RESUME")
        stale = {"beats": {"engine": {"age": 200}}}
        self.assertEqual(
            [watch.evaluate(t, True, stale) for t in range(515, 550, 5)],
            ["OK"] * 4 + ["STALLED"] * 2 + ["RESTART"],
        )
        budget = health.Window(2, 60)
        self.assertEqual(
            [budget.take(t) for t in (0, 1, 2, 60)], [True, True, False, True]
        )

    def test_unresponsive_subprocess(self):
        import service
        import signal

        with subprocess.Popen(
            [sys.executable, "-I", "-S", "-c", "import time;time.sleep(60)"]
        ) as proc:
            try:
                proc.send_signal(signal.SIGSTOP)
                os.waitpid(proc.pid, os.WUNTRACED)
                with patch("service.log") as log:
                    service.terminate(proc, 0.2)
                    log.assert_called_once()
                self.assertEqual(proc.returncode, -signal.SIGKILL)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(3)

    def test_live_supervisor_hung_http_then_engine(self):
        # Inject only into a disposable child copy. No fault commands on the server.
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            root = home / ".poly-practice"
            provision(root, secrets.token_urlsafe(23))
            base = Path(__file__).resolve().parents[1]
            shutil.copytree(
                base / "practice",
                home / "practice",
                ignore=shutil.ignore_patterns("__pycache__"),
            )
            from tests.android_compat import omit_link

            omit_link(home)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            for name in ("service.py", "practice/web.py", "run.py"):
                (home / name).write_text(
                    (base / name).read_text().replace("8501", str(port))
                )
            f = home / "service.py"
            f.write_text(
                f.read_text().replace(
                    "def supervise():",
                    "def supervise():\n    health.CHECK=1\n    health.STALL=3\n    health.Probe.check.__defaults__=(.4,)",
                )
            )
            f = home / "run.py"
            f.write_text(
                f.read_text().replace(
                    "    serve()",
                    """    from practice.web import Handler,Engine
    import time
    original_get=Handler.do_GET
    original_cycle=Engine.cycle
    def broken(self):
        if self.server.generation==1 and not Path("fixed").exists():
            time.sleep(.6)
            return
        original_get(self)
    def stall(self):
        if Path("stall").exists():
            Path("stall").unlink()
            time.sleep(60)
        return original_cycle(self)
    Handler.do_GET=broken
    Engine.cycle=stall
    serve()""",
                )
            )
            log = root / "service.log"

            def seen(kind):
                return log.exists() and kind in log.read_text()

            with subprocess.Popen(
                [sys.executable, "-I", "-S", "service.py", "supervise"],
                cwd=home,
                env=dict(HOME=tmp, PATH=os.environ["PATH"]),
                stdout=subprocess.DEVNULL,
            ) as supervisor:
                try:
                    eventually(lambda: seen("LISTENER_RECOVERED"), 20)
                    self.assertEqual(log.read_text().count("WORKER_START"), 1)
                    (home / "fixed").touch()
                    eventually(lambda: seen("WATCH_OK"), 6)
                    (home / "stall").touch()
                    eventually(lambda: seen("WATCH_STALLED"), 12)
                    eventually(lambda: seen("SHUTDOWN_FAILURE"), 15)
                    eventually(lambda: log.read_text().count("WATCH_OK") == 2, 12)
                    self.assertIn("TECHNICAL_RESTART", log.read_text())
                    self.assertEqual(log.read_text().count("WORKER_START"), 2)
                finally:
                    (root / "disabled").touch()
                    supervisor.wait(22)
            self.assertTrue(seen("VOLUNTARY_STOP"))
