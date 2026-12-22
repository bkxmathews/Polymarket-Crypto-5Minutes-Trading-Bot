"""Synthetic replays only. No network, funds or performance claims."""

import json
import threading
import unittest
import time
from decimal import Decimal as D
from unittest.mock import MagicMock, patch
from practice import feeds, experts, quant, paper, stream
from practice.lab import Lab
from practice.risk import control, command
from tests.samples import m
from tests import test_phase5 as old

BASE = 1_798_000_000
clock = dict(offset=0, uncertainty=0.05, n=4)


def tick(i, t, p=100, maker=False):
    return dict(
        e="aggTrade",
        s="BTCUSDT",
        a=i,
        f=i,
        l=i,
        m=maker,
        T=int((BASE + t) * 1000),
        p=str(p),
        q="2",
    )


def snapshot():
    s = feeds.Series()
    for i in range(70):
        s.accept(
            tick(i, 279 + i, 100 + (i - 1) / 100, i % 2 == 0),
            BASE + 279 + i + 0.1,
            i,
            i + 0.02,
            clock,
            "Binance WS",
        )
    return s


def fakehub():
    h = feeds.Hub(capacity=1)
    h.assets = feeds.ASSETS
    h.series = {a: feeds.Series() for a in h.assets}
    return h


class Streams(unittest.TestCase):
    def test_clock_and_expiry(self):
        c = feeds.Clock()
        for i in range(3):
            c.add(100 + i - 0.45, 100 + i, 0.4, i)
        self.assertAlmostEqual(c.estimate(4)["offset"], -0.65)
        self.assertAlmostEqual(c.estimate(4)["uncertainty"], 0.2)
        self.assertIsNone(c.estimate(160))
        with self.assertRaises(ValueError):
            c.add(200, 200, 5, 200)

    def test_idle_and_offline(self):
        s = feeds.Series()
        self.assertEqual(
            s.view(BASE + 350, 70, clock, True, None)["state"], "CONNECTED_IDLE"
        )
        self.assertEqual(s.view(BASE + 350, 70, clock, False, None)["state"], "OFFLINE")
        self.assertEqual(
            snapshot().view(BASE + 380, 100, clock, True, None)["quality"], "STALE"
        )
        self.assertFalse(snapshot().view(BASE + 350, 70, None, True, None)["usable"])

    def test_divergence_and_candles(self):
        s = snapshot()
        self.assertEqual(s.bars[1][:5], [BASE + 280, 100, 100.04, 100, 100.04])
        self.assertAlmostEqual(s.bars[1][5], 600.12)
        self.assertAlmostEqual(s.bars[1][6], 400.08)
        v = s.view(BASE + 350, 70, clock, True, None)
        self.assertTrue(v["usable"])
        self.assertEqual(v["bars"][-1][0], BASE + 335)
        self.assertEqual(v["latency_ms"]["p99"], 100)
        self.assertEqual(v["queue_ms"]["p50"], 20)
        bad = s.view(
            BASE + 350,
            70,
            clock,
            True,
            dict(price=95, trade=BASE + 349, received=BASE + 349),
        )
        self.assertEqual(bad["quality"], "DIVERGENCE")
        self.assertFalse(bad["usable"])

    def test_order_and_gaps(self):
        s = snapshot()
        for i, t in [(69, 349), (68, 348), (70, 347), (70, 349), (71, 370), (72, 366)]:
            s.accept(tick(i, t), BASE + 366, 80, 80, clock, "Binance WS")
        for k, n in dict(
            duplicate=1, out_of_order=2, expired=1, future=1, gaps=1
        ).items():
            self.assertEqual(s.stats[k], n)
        self.assertEqual(len(s.bars), 1)

    def test_multiplex_and_backpressure(self):
        h = fakehub()
        self.assertEqual(len(feeds.groups(h.assets, True)), 2)
        url = feeds.url_for(h.assets, "aggTrade")
        for a in h.assets:
            key = a + "usdt@aggTrade"
            self.assertIn(key, url)
            frame = json.dumps(
                dict(stream=key, data=tick(1, 349) | dict(s=a.upper() + "USDT"))
            )
            h.dispatch(h.stop, h.assets, frame, 350, 70)
            self.assertEqual(h.q.get_nowait()[0], a)
        for i in range(2):
            h.dispatch(h.stop, h.assets, frame, 350, 70)
        self.assertEqual(h.series[a].stats["dropped"], 1)
        with self.assertRaises(ValueError):
            h.dispatch(h.stop, h.assets, frame.replace("USDT", "USD"), 350, 70)

    def test_reconnect(self):
        h = fakehub()
        ctx = MagicMock()

        def recv(timeout):
            self.assertIn("hype", h.connected)
            h.stop.set()
            raise TimeoutError()

        ctx.__enter__.return_value.recv.side_effect = recv
        h.connect = MagicMock(side_effect=[OSError(), ctx])
        with patch.object(h.stop, "wait", return_value=False):
            h.listen(h.stop, h.assets)
        self.assertEqual(h.connect.call_count, 2)
        self.assertEqual(h.series["btc"].stats["disconnects"], 1)

    def test_rollover(self):
        from dataclasses import replace

        stop = threading.Event()
        connect = MagicMock()
        router = stream.Router(connect)
        router.tapes = {m.cid: stream.Tape(m)}
        ws = connect.return_value.__enter__.return_value

        def recv(timeout):
            if ws.send.call_count == 1:
                router.tapes = {
                    "new": stream.Tape(replace(m, cid="new", up="33", down="44"))
                }
            else:
                stop.set()
            return "PONG"

        ws.recv.side_effect = recv
        router.run(stop)
        self.assertEqual(connect.call_count, 1)
        self.assertEqual(
            [
                json.loads(call.args[0]).get("operation")
                for call in ws.send.call_args_list
            ],
            [None, "subscribe", "unsubscribe"],
        )

    def test_trade_and_http_switch(self):
        s = snapshot()
        s.accept(
            dict(e="trade", t=70, m=True, p="99", q="3", T=BASE * 1000 + 349000),
            BASE + 349.1,
            70,
            70,
            clock,
            "Binance WS",
        )
        self.assertEqual(s.bars[-1][4], 99)
        s.accept(tick(501, 350), BASE + 350.2, 71, 71, clock, "Binance HTTP")
        v = s.view(BASE + 351, 72, clock, False, None)
        self.assertEqual(v["state"], "HTTP")
        self.assertFalse(v["usable"])
        self.assertEqual(v["stats"]["source_change"], 1)
        with self.assertRaises(ValueError):
            s.accept(tick(502, 351, p="NaN"), BASE + 351, 72, 72, clock, "Binance HTTP")

    def test_http_failure(self):
        h = fakehub()

        def fail(url):
            h.stop.set()
            raise OSError()

        with patch.object(feeds, "fetch", fail):
            h.poll(h.stop, h.assets)
        self.assertEqual(h.errors["clock_OSError"], 1)


class Learning(unittest.TestCase):
    setUp = old.Prospective.setUp
    seed = old.Prospective.seed

    def prepare(self):
        self.feed = snapshot().view(BASE + 350, 70, clock, True, None)
        self.feat = quant.features(
            m, *old.pair(), [(t, D(".495")) for t in (335, 340, 345)], 350
        )
        self.x, _ = experts.features(*old.pair(), self.feat, self.feed)
        self.lab = Lab(self.s)

    def test_engine_warmup(self):
        from practice.engine import Engine

        self.prepare()
        e = Engine(self.s)
        e.lab.connect = None
        e.history["btc"] = ((m.cid, 2), [(t, D(".495")) for t in (335, 340, 345)])
        e.last_stamp["btc"] = 345
        with (
            patch(
                "practice.engine.get",
                return_value=old.gamma() | dict(outcomePrices=[".5", ".5"]),
            ),
            patch(
                "practice.engine.book",
                side_effect=lambda market, side: old.pair()[int(side == "DOWN")],
            ),
            patch("time.time", return_value=350),
            patch.object(e.lab.hub, "snapshot", return_value=self.feed),
        ):
            e.scan("btc", "RUN", self.c, 2)
        with self.s.tx(False) as db:
            r = db.execute("select x,report from specialist_samples").fetchone()
            self.assertIsNotNone(
                r, list(map(tuple, db.execute("select * from events")))
            )
            self.assertEqual(json.loads(r[0]), self.x)
            self.assertFalse(json.loads(r[1])["prediction"]["ready"])
            self.assertEqual(
                db.execute(
                    "select count(*) from lab_orders where strategy='phase6'"
                ).fetchone()[0],
                0,
            )

    def test_purge(self):
        self.prepare()
        with self.s.tx() as db:
            for i in range(230):
                t = 300 - i * 300
                db.execute(
                    "insert into specialist_samples values(?,?,?,?,?,?,?,?,?,?)",
                    (
                        str(i),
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
                    (
                        str(i),
                        "UP",
                        500 if i == 2 else t + 301,
                        "Binance" if i == 3 else experts.SOURCE,
                    ),
                )
            parts = experts.history(db, m, 0, 350)
            self.assertEqual(list(map(len, parts)), [125, 60, 40])

    def test_no_skill(self):
        self.prepare()
        rows = [(self.x, 0.5, i % 2) for i in range(120)]
        for model in (experts.fit([], [], []), experts.fit(rows, rows[:60], rows[:40])):
            self.assertFalse(experts.predict(model, self.x, D(".5"), 350)["ready"])
        self.assertIsNone(
            experts.features(*old.pair(), self.feat, dict(usable=False))[0]
        )

    def test_stump(self):
        tree = experts.stump([([1, i % 2], 0.5, i % 2) for i in range(100)])
        self.assertGreater(experts.infer("book", tree, dict(book=dict(a=1)), 0.5), 0.8)
        self.assertLess(experts.infer("book", tree, dict(book=dict(a=0)), 0.5), 0.2)

    def test_end_to_end(self):
        self.prepare()
        self.seed()
        with self.s.tx() as db:
            for i in range(1, 231):
                t = 300 - i * 300
                cid = "train-" + str(i)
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
        with patch("time.time", return_value=350):
            self.lab.challenge(
                m,
                *old.pair(),
                350,
                self.c,
                2,
                self.feat,
                dict(horizon=0, prior=D(".495"), up=D(".495")),
                True,
                self.feed,
                True,
                time.monotonic(),
            )
        r = self.lab.hub.latest["btc"]
        p = r["prediction"]
        self.assertAlmostEqual(sum(a["weight"] for a in p["agents"].values()), 1)
        self.assertTrue(p["ready"], p["reason"])
        self.assertEqual(p["score"]["calibration"][0]["rate"], 0.9)
        self.assertEqual(r.get("execution"), "PENDING", r.get("offers", r["reason"]))
        with self.s.tx() as db:
            for t in (350, 355, 355):
                paper.advance(
                    db, m, dict(zip(("UP", "DOWN"), old.pair(t))), self.c, 2, t
                )
                self.assertEqual(
                    [row[0] for row in db.execute("select state from lab_orders")],
                    ["PENDING" if t == 350 else "FILLED"],
                )
            self.assertEqual(db.execute("select count(*) from orders").fetchone()[0], 0)
            db.execute(
                "insert into outcomes values(?,?,?,?)",
                (m.cid, "DOWN", 601, experts.SOURCE),
            )
            self.assertFalse(experts.prospective(db, 600)["paired"])
            pair = next(iter(experts.prospective(db, 602)["paired"].values()))
            self.assertEqual(pair["ensemble"]["n"], pair["consensus"]["n"])
        command(self.s, "KILL")
        with self.s.tx(False) as db:
            self.assertEqual(control(db)[0], "KILL")
            self.assertEqual(db.execute("pragma integrity_check").fetchone()[0], "ok")
