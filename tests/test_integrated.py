import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from practice.engine import Engine
from practice.ledger import Ledger
from practice.risk import command, config
from practice.web import snapshot, start_server
from tests.samples import depth, gamma


class Integration(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_isolation(self):
        script = """import sys
sys.path.append('.')
from practice.web import Engine
assert not ({'web3','py_clob_client_v2','py_clob_client','redis','dotenv','nautilus_trader','bot','eth_account'} & sys.modules.keys())
"""
        subprocess.run([sys.executable, "-I", "-S", "-c", script], check=True)
        self.assertNotEqual(
            subprocess.run([sys.executable, "-I", "-S", "run.py", "--live"]).returncode,
            0,
        )

    def test_lock_server_and_cross_origin(self):
        import secrets
        from practice.access import provision
        from tests.test_server import Browser

        pw = secrets.token_urlsafe(24)
        ca = provision(self.root, pw)
        server = start_server(self.root, 0)
        browser = Browser(ca, server.server_port)
        address = "https://127.0.0.1:" + str(server.server_port)

        def cleanup():
            server.done.set()
            server.wake.set()
            server.worker.join()
            server.shutdown()
            server.server_close()
            server.lock_file.close()

        self.addCleanup(cleanup)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        with self.assertRaises(RuntimeError):
            start_server(self.root, 0)
        with urlopen(address, timeout=3, context=browser.ctx) as r:
            self.assertIn(b"Intervalo", r.read())
        self.assertEqual(browser.login(pw)[0], 303)
        with urlopen(
            Request(address + "/state", headers={"Cookie": browser.cookie}),
            timeout=3,
            context=browser.ctx,
        ) as r:
            self.assertEqual(json.load(r)["mode"], "STOP")
        with self.assertRaises(HTTPError) as caught:
            urlopen(
                Request(
                    address + "/control",
                    data=b'{"action":"RUN"}',
                    headers={
                        "Content-Type": "application/json",
                        "Origin": "http://attacker.invalid",
                        "Cookie": browser.cookie,
                        "X-CSRF-Token": browser.csrf,
                    },
                ),
                timeout=2,
                context=browser.ctx,
            )
        with caught.exception as response:
            self.assertEqual(response.code, 403)

    def test_bad_config(self):
        for bad in (
            dict(stake="-1"),
            dict(stake="NaN"),
            dict(stake="22", per_order="16"),
            dict(slots=True),
            dict(assets=["foo"]),
            dict(mode="LIVE"),
            dict(stake="Infinity"),
        ):
            with self.assertRaises(ValueError):
                config(bad)

    def test_engine(self):
        s = Ledger(self.root / "data")
        e = Engine(s)
        command(s, "RUN")
        with patch("practice.engine.get", side_effect=TimeoutError):
            e.scan("btc", "RUN", config({}), 1)
            self.assertFalse(snapshot(s)["markets"]["btc"]["online"])
        for t, p in enumerate([40, 42, 45, 49, 50], 350):

            def books(m, side):
                return depth(side, p if side == "UP" else 101 - p, size=3, now=t)

            with (
                patch(
                    "practice.engine.get",
                    return_value=gamma() | {"outcomePrices": [".5", ".5"]},
                ),
                patch("practice.engine.book", books),
                patch("time.time", return_value=t),
            ):
                e.scan("btc", "RUN", config({}), 1)
        view = snapshot(s)
        # V2 momentum alone used to trigger an unvalidated exploratory purchase.
        self.assertEqual(view["orders"], [])
        self.assertEqual(view["markets"]["btc"]["signal"], "ABSTER")
        self.assertEqual(view["markets"]["btc"]["legacy"]["signal"], "UP")
        self.assertEqual(view["stats"], [])
        self.assertEqual(view["account"]["pnl"], 0)

    def test_temporal_validation(self):
        from practice.evaluation import estimate
        from decimal import Decimal as D

        s = Ledger(self.root / "data")
        with s.tx() as db:
            for i in range(123):
                db.execute(
                    "insert into orders values(?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        str(i),
                        "btc",
                        300 * i,
                        str(i),
                        "{}",
                        "UP",
                        "11",
                        1000000,
                        ".5",
                        300 * i,
                        "FILLED",
                    ),
                )
                db.execute(
                    "insert into results values(?,?,?,?,?)",
                    (
                        str(i),
                        300 * i + 301,
                        "UP" if i < 120 else "DOWN",
                        0,
                        "synthetic",
                    ),
                )
            early = estimate(db, "btc", "UP", D(".5"), D(".05"), 30000)
            self.assertNotIn("frequency", early)
            out = estimate(db, "btc", "UP", D(".5"), D(".05"), 36600)
            self.assertEqual(out["samples"], 121)
            self.assertEqual(out["training"], 80)
            self.assertEqual(out["validation_frequency"], D(39) / 40)
            self.assertEqual(out["expected_per_share"], D(".4875"))
