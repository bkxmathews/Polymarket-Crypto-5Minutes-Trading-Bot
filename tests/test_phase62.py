"""F6.2 stress, timing, and prospective-learning regressions without exchange access."""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal as D
from email.utils import formatdate
from io import BytesIO
import json
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError
from practice import experts, feeds, ledger, market, paper, risk, traffic
from practice.engine import Engine
from tests import soak62, test_phase6 as previous
from tests.samples import m
from tests.test_ingestion import BASE, message
from tests.test_phase5 import pair, gamma


class Network(unittest.TestCase):
    def test_retry_after_429_and_close(self):
        gate = traffic.Gate(1)
        fd = BytesIO()
        error = HTTPError(feeds.USD, 429, "fixture", {"Retry-After": "42"}, fd)
        with (
            patch.object(market, "gate", return_value=gate),
            patch("urllib.request.build_opener") as opener,
        ):
            opener.return_value.open.side_effect = error
            with self.assertRaises(HTTPError):
                feeds.fetch(feeds.USD)
            self.assertTrue(fd.closed)
            with self.assertRaises(traffic.CoolingDown):
                feeds.fetch(feeds.USD)
            self.assertEqual(opener.call_count, 1)
        self.assertGreater(gate.report()["cooldown_s"], 40)
        with patch("time.time", return_value=100):
            self.assertEqual(traffic.retry_seconds(formatdate(180, usegmt=True)), 80)
        self.assertEqual(traffic.retry_seconds("broken"), 30)

    def test_concurrency(self):
        gate = traffic.Gate(2)
        started = threading.Barrier(2, timeout=2)

        def request(i):
            with gate.request():
                if i < 2:
                    started.wait()
                time.sleep(0.005)

        with ThreadPoolExecutor(6) as pool:
            list(pool.map(request, range(12)))
        self.assertEqual(gate.report()["peak"], 2)
        self.assertEqual(gate.report()["active"], 0)

    def test_clock_outage_and_resume(self):
        clock = feeds.Clock()
        for i in range(3):
            clock.add(BASE + 0.1, BASE, 0.2, i)
        with self.assertRaisesRegex(ValueError, "clock_rtt"):
            clock.add(BASE + 2, BASE, 4, 5)
        self.assertIsNotNone(clock.estimate(7))
        self.assertIsNone(clock.estimate(160))
        for i in range(3):
            clock.add(BASE - 0.4, BASE, 0.2, 161 + i)
        self.assertAlmostEqual(clock.estimate(165)["offset"], -0.5, places=5)
        self.assertEqual(clock.diagnostics(165)["rtt_ms"]["p95"], 4000)

    def test_slow_coinbase_cannot_block_clock(self):
        block = threading.Event()
        hit = threading.Event()
        ready = threading.Event()

        def fetch(url):
            if url == feeds.USD:
                hit.set()
                block.wait(3)
                raise TimeoutError()
            ready.set()
            return dict(serverTime=int(time.time() * 1000))

        h = feeds.Hub()
        h.assets = ("btc",)
        h.series = {"btc": feeds.Series()}
        args = [(h.poll, (h.stop, h.assets)), (h.synchronize, (h.stop,))]
        jobs = [threading.Thread(target=f, args=a) for f, a in args]
        with patch.object(feeds, "fetch", fetch):
            try:
                jobs[0].start()
                self.assertTrue(hit.wait(2))
                jobs[1].start()
                self.assertTrue(ready.wait(1))
                self.assertTrue(jobs[0].is_alive())
            finally:
                h.stop.set()
                block.set()
                for job in jobs:
                    if job.ident:
                        job.join(2)
        self.assertFalse(any(t.is_alive() for t in jobs))

    def test_ping_timeout_reconnect(self):
        h = previous.fakehub()
        error = OSError()
        error.sent = SimpleNamespace(reason="keepalive ping timeout")

        def recover(*args, **kwargs):
            h.stop.set()
            return MagicMock()

        h.connect = MagicMock(side_effect=[error, MagicMock()])

        def wait(delay):
            h.connect.side_effect = recover

        with patch.object(h.stop, "wait", side_effect=wait):
            h.listen(h.stop, h.assets)
        self.assertEqual(h.errors["WS_keepalive_timeout"], 1)
        self.assertEqual(h.connect.call_count, 2)
        self.assertEqual(h.connect.call_args.kwargs["ping_timeout"], 10)

    def test_overlap_filtered_before_queue(self):
        h = previous.fakehub()
        a = "hype"
        mono = [110.0]
        series = h.series[a]
        for t in range(3):
            h.clock.add(BASE, BASE, 0, 96 + t)
        series.accept(
            message(101, asset=a), BASE + 505.2, 100, 100, previous.clock, "Binance WS"
        )
        h.connected.add(a)
        urls = []

        def load(url):
            urls.append(url)
            return [message(j, "HTTP") for j in range(2, 102)]

        def wait(_):
            mono[0] += 0.5
            if mono[0] >= 210:
                h.stop.set()

        with (
            patch.object(
                feeds,
                "time",
                SimpleNamespace(
                    time=lambda: BASE + 405 + mono[0], monotonic=lambda: mono[0]
                ),
            ),
            patch.object(feeds, "fetch", load),
            patch.object(h.stop, "wait", wait),
        ):
            h.poll(h.stop, (a,))
        self.assertIn("fromId=" + str(message(102)["a"]), urls[0])
        self.assertEqual(len(urls), 5)
        self.assertEqual(series.stats["http_known"], 500)
        self.assertEqual(series.stats["source_overlap"], 0)
        self.assertEqual(h.q.qsize(), 0)

    def test_window_excludes_unobserved_time(self):
        h = feeds.Hub()
        h.availability["btc"] = deque(
            [(1, "OK", True), (3, "STALE", False), (103, "OK", True)]
        )
        r = h.availability_report()["btc"]
        self.assertEqual((r["span_s"], r["observed_s"], r["fraction"]), (102, 5, 0.4))

    def test_retry_after_and_failures(self):
        gate = traffic.Gate(1)
        for i in range(3):
            with self.assertRaises(TimeoutError):
                with gate.request():
                    raise TimeoutError()
        self.assertGreater(gate.report()["cooldown_s"], 0)
        with self.assertRaises(traffic.CoolingDown):
            with gate.request():
                self.fail("unexpected provider access")
        self.assertEqual(gate.report()["active"], 0)

    def test_integrated(self):
        report = soak62.run(7)
        self.assertEqual(report["integrity"], "ok")
        self.assertFalse(report["errors"])
        self.assertEqual(report["rows"]["orders"] + report["rows"]["lab_orders"], 0)
        self.assertGreaterEqual(report["rows"]["decisions"], 7)
        self.assertEqual(len(report["windows"]), 7)
        self.assertIn("sqlite", report["latest"])
        self.assertLessEqual(
            report["resources"]["threads"]["peak"],
            report["resources"]["threads"]["first"] + 24,
        )


class Research(unittest.TestCase):
    setUp = previous.Learning.setUp
    prepare = previous.Learning.prepare

    def test_pause_fit_restart_label_and_compare(self):
        self.prepare()
        risk.command(self.s, "PAUSE")
        with self.s.tx() as db:
            for i in range(1, 231):
                t = 300 - i * 300
                cid = "seed-" + str(i)
                db.execute(
                    "insert into specialist_samples values(?,?,?,?,?,?,?,?,?,?)",
                    (
                        cid,
                        "btc",
                        t,
                        0,
                        experts.VERSION,
                        t + 50,
                        "range",
                        0.495,
                        paper.dump(self.x),
                        '{"prediction":{}}',
                    ),
                )
                db.execute(
                    "insert into outcomes values(?,?,?,?)",
                    (cid, "UP" if i % 10 else "DOWN", t + 301, experts.SOURCE),
                )
        e = Engine(self.s)
        e.lab.connect = None
        e.history["btc"] = ((m.cid, 3), [(t, D(".495")) for t in (335, 340, 345)])
        e.last_stamp["btc"] = 345
        counter = {"UP": 0, "DOWN": 0}

        def read(contract, side):
            counter[side] += 1
            return pair(348 + counter[side])[int(side == "DOWN")]

        with (
            patch(
                "practice.engine.get",
                return_value=gamma()
                | dict(outcomePrices=[".9", ".1"], updatedAt="1970-01-01T00:05:00Z"),
            ),
            patch("practice.engine.book", side_effect=read),
            patch("time.time", return_value=350),
            patch.object(e.lab.hub, "snapshot", return_value=self.feed),
        ):
            e.scan("btc", "PAUSE", self.c, 3)
        self.assertEqual(counter, {"UP": 2, "DOWN": 2})
        restarted = ledger.Ledger(self.s.path)
        with restarted.tx(False) as db:
            p = json.loads(
                db.execute(
                    "select report from specialist_samples where cid=?", (m.cid,)
                ).fetchone()[0]
            )["prediction"]
            self.assertTrue(p["ready"], p["reason"])
            self.assertEqual(set(p["simple"]), set(experts.SIMPLE))
            self.assertEqual(db.execute("select count(*) from orders").fetchone()[0], 0)
            self.assertEqual(
                db.execute("select count(*) from lab_orders").fetchone()[0], 0
            )
            rows = experts.history(db, m, 0, 350)
            restored = experts.predict(experts.fit(*rows), self.x, D(".495"), 350)
            self.assertAlmostEqual(float(restored["up"]), float(p["up"]))
            progress = experts.progress(db, ["btc"], 350)["by_asset"]["btc"][0]
            self.assertTrue(progress["ready_to_fit"])
            self.assertEqual(progress["eligible"], 230)
            self.assertFalse(experts.prospective(db, 350)["matched62"])
        official = dict(
            condition_id=m.cid,
            market_slug=m.slug,
            closed=True,
            tokens=[
                dict(outcome=side, token_id=m.token(side), winner=side == "UP")
                for side in ("UP", "DOWN")
            ],
        )
        with (
            patch("practice.engine.get", return_value=official),
            patch("time.time", return_value=605),
        ):
            e.label(m)
        with restarted.tx(False) as db:
            self.assertFalse(experts.prospective(db, 604)["matched62"])
            metrics = next(iter(experts.prospective(db, 606)["matched62"].values()))
            self.assertEqual(len(metrics), 8)
            self.assertTrue(
                all(v["n"] == 1 and v["approx_ci95"] is None for v in metrics.values())
            )

    def test_sign_fit_does_not_see_selection(self):
        self.prepare()
        train = [(self.x, 0.5, i % 2) for i in range(120)]
        other = [(self.x, 0.5, 1)] * 60
        self.assertEqual(
            experts.fit(train, other, other[:40])["simple"],
            experts.fit(train, train[:60], train[:40])["simple"],
        )
