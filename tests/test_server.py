import http.client
import json
import os
from pathlib import Path
import re
import secrets
import signal
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from urllib.parse import urlencode
from unittest.mock import patch

from practice.access import Access, provision, host, TTL
from practice.web import start_server


class Browser:
    def __init__(self, ca, port):
        self.ctx = ssl.create_default_context(cafile=str(ca))
        self.port = port
        self.origin = f"https://127.0.0.1:{port}"
        self.cookie = ""
        self.csrf = ""

    def request(self, path, payload=None, **headers):
        conn = http.client.HTTPSConnection(
            "127.0.0.1", self.port, timeout=5, context=self.ctx
        )
        h = {"Cookie": self.cookie}
        if payload is not None:
            h.update(
                {
                    "Origin": self.origin,
                    "Content-Type": "application/json",
                    "X-CSRF-Token": self.csrf,
                }
            )
            if isinstance(payload, dict):
                payload = json.dumps(payload)
        h.update(headers)
        try:
            conn.request("GET" if payload is None else "POST", path, payload, h)
            r = conn.getresponse()
            cookie = r.getheader("Set-Cookie", "")
            if cookie:
                self.cookie = cookie.split(";")[0]
            return r.status, r.read(), cookie
        finally:
            conn.close()

    def login(self, password):
        nonce = re.search(b'name="nonce" value="([^"]+)"', self.request("/")[1])[1]
        code, _, cookie = self.request(
            "/login",
            urlencode(dict(password=password, nonce=nonce)),
            **{"Content-Type": "application/x-www-form-urlencoded"},
        )
        if code == 303:
            self.csrf = json.loads(self.request("/state")[1])["csrf"]
        return code, cookie


class Security(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.pw = secrets.token_urlsafe(20)
        self.ca = provision(self.root, self.pw)
        self.s = start_server(self.root, 0)
        self.addCleanup(self.cleanup)
        threading.Thread(target=self.s.serve_forever, daemon=True).start()
        self.b = Browser(self.ca, self.s.server_port)

    def cleanup(self):
        self.s.shutdown()
        self.s.done.set()
        self.s.wake.set()
        self.s.worker.join()
        self.s.server_close()
        self.s.lock_file.close()

    def test_routes(self):
        b = self.b
        for path in ["/state", "/research", "/app.js", "/control", "/logs"]:
            self.assertEqual(b.request(path)[0], 401)
        for action in ["KILL", "RESET", "RUN", "SAVE", "PAUSE", "STOP"]:
            self.assertEqual(b.request("/control", dict(action=action))[0], 401)
        self.assertEqual(b.request("/", Host="attacker.invalid")[0], 403)
        self.assertEqual(
            b.request(
                "/login",
                "password=bad",
                **{"Content-Type": "application/x-www-form-urlencoded"},
            )[0],
            403,
        )
        code, cookie = b.login(self.pw)
        self.assertEqual(code, 303)
        for flag in [
            "Secure",
            "HttpOnly",
            "SameSite=Strict",
            "Max-Age=" + str(TTL),
            "Path=/",
        ]:
            self.assertIn(flag, cookie)
        for h in [
            {"Origin": "null"},
            {"Origin": "https://attacker.invalid"},
            {"X-CSRF-Token": "invalid"},
        ]:
            self.assertEqual(b.request("/control", dict(action="KILL"), **h)[0], 403)
        self.assertEqual(
            b.request(
                "/control", dict(action="KILL"), **{"X-Forwarded-For": "10.23.0.1"}
            )[0],
            200,
        )
        state = json.loads(b.request("/state")[1])
        self.assertEqual(state["mode"], "KILL")
        evt = next(e for e in state["events"] if e["kind"] == "KILL")
        self.assertIn("IP 127.0.0.1 · sessão", evt["detail"])
        self.assertNotIn("10.23.0.1", evt["detail"])
        self.assertNotIn(cookie.split(";")[0].split("=")[1], str(state["events"]))
        self.assertEqual(b.request("/research")[0], 200)
        previous = b.cookie
        self.assertEqual(b.request("/logout", {})[0], 200)
        self.assertIsNone(Access(self.root).session(previous))

    def test_expiry_and_restart(self):
        self.b.login(self.pw)
        access = Access(self.root)
        self.assertTrue(access.session(self.b.cookie))
        with access.tx() as db:
            db.execute("update sessions set expires=0")
        self.assertEqual(self.b.request("/state")[0], 401)
        self.assertEqual(self.b.request("/control", dict(action="RUN"))[0], 401)

    def test_engine_failure_differs_from_command(self):
        from practice.engine import Engine

        e = Engine(self.s.store)
        with patch.object(e, "cycle", side_effect=RuntimeError("test")):
            e.loop(threading.Event(), threading.Event())
        with self.s.store.tx(False) as db:
            self.assertEqual(
                db.execute("select mode from control").fetchone()[0], "KILL"
            )
            self.assertEqual(
                db.execute(
                    "select count(*) from events where kind='FAIL_SAFE'"
                ).fetchone()[0],
                1,
            )
            self.assertEqual(
                db.execute("select count(*) from events where kind='KILL'").fetchone()[
                    0
                ],
                0,
            )

    def test_rate_persists(self):
        for i in range(5):
            self.assertEqual(self.b.login("invalid")[0], 401)
        self.assertEqual(Access(self.root).login("127.0.0.1", self.pw)[0], 429)
        with patch("practice.access.time.time", return_value=time.time() + 901):
            self.assertEqual(Access(self.root).login("127.0.0.1", self.pw)[0], 200)

    def test_only_tls(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.s.server_port, timeout=3)
        with self.assertRaises(OSError):
            conn.request("GET", "/state")
            conn.getresponse()
        conn.close()
        with self.assertRaises(ssl.SSLCertVerificationError):
            with ssl.create_default_context().wrap_socket(
                __import__("socket").socket(), server_hostname="127.0.0.1"
            ) as sock:
                sock.connect(("127.0.0.1", self.s.server_port))
        for address in [
            "0.0.0.0",
            "8.8.8.8",
            "::",
            "169.254.1.1",
            "100.64.0.1",
            "localhost",
        ]:
            with self.assertRaises(ValueError):
                host(address)
        self.assertEqual(host("192.168.5.6"), "192.168.5.6")


class Supervisor(unittest.TestCase):
    def test_real_child_restarts(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            root = home / ".poly-practice"
            pw = secrets.token_urlsafe(23)
            ca = provision(root, pw)
            # Isolate this process test from any installed server, even on a phone.
            import shutil

            work = home / "copy"
            work.mkdir()
            base = Path(__file__).resolve().parents[1]
            for name in ("run.py", "server.sh", "service.py"):
                shutil.copy(base / name, work / name)
            shutil.copytree(base / "practice", work / "practice")
            import socket

            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            for file in (work / "practice/web.py", work / "service.py"):
                file.write_text(file.read_text().replace("8501", str(port)))
            env = dict(HOME=temp, PATH=os.environ["PATH"])

            def cli(action, ok=True):
                return subprocess.run(
                    [sys.executable, "-I", "-S", "service.py", action],
                    env=env,
                    cwd=work,
                    capture_output=True,
                    timeout=35,
                    check=ok,
                )

            b = Browser(ca, port)

            def wait_ready(status):
                for _ in range(120):
                    try:
                        code, body, _ = b.request("/state")
                        if code == status:
                            return json.loads(body)
                    except OSError:
                        pass
                    time.sleep(0.1)
                self.fail((root / "service.log").read_text()[-500:])

            def crash():
                pid = int(
                    re.findall(
                        "WORKER_START pid=(\\d+)", (root / "service.log").read_text()
                    )[-1]
                )
                os.kill(pid, signal.SIGKILL)
                time.sleep(0.25)
                return wait_ready(200)

            try:
                downloads = home / "storage" / "downloads"
                downloads.mkdir(parents=True)
                cli("export-ca")
                self.assertEqual(
                    [f.read_bytes() for f in downloads.iterdir()], [ca.read_bytes()]
                )
                cli("enable-boot")
                self.assertIn(
                    "server.sh", (home / ".termux/boot/50-poly-practice").read_text()
                )
                cli("boot")
                wait_ready(401)
                self.assertNotEqual(cli("start", False).returncode, 0)
                self.assertEqual(b.login(pw)[0], 303)
                initial = json.loads(b.request("/state")[1])["session"]["heartbeat"]
                time.sleep(2.4)
                self.assertGreater(
                    json.loads(b.request("/state")[1])["session"]["heartbeat"], initial
                )
                # Recovery fixture. A resumed PAUSE can consult public quotes.
                with sqlite3.connect(root / "practice.sqlite") as db:
                    db.execute("update control set mode='RUN'")
                self.assertEqual(crash()["mode"], "PAUSE")
                self.assertEqual(b.request("/control", dict(action="KILL"))[0], 200)
                self.assertEqual(crash()["mode"], "KILL")
                self.assertEqual(b.request("/control", dict(action="RUN"))[0], 400)
                supervisor = int((root / "supervisor.lock").read_text())
                os.kill(supervisor, signal.SIGTERM)
                for _ in range(180):
                    if "SUPERVISOR_EXIT" in (root / "service.log").read_text():
                        break
                    time.sleep(0.15)
                self.assertFalse((root / "disabled").exists())
                cli("boot")
                self.assertEqual(wait_ready(200)["mode"], "KILL")
                cli("stop")
                cli("boot")
                self.assertTrue((root / "disabled").exists())
                with sqlite3.connect(root / "practice.sqlite") as db:
                    self.assertEqual(
                        db.execute("pragma integrity_check").fetchone()[0], "ok"
                    )
                    self.assertEqual(
                        db.execute("select mode from control").fetchone()[0], "KILL"
                    )
                self.assertIn("TECHNICAL_RESTART", (root / "service.log").read_text())
            finally:
                cli("stop")
