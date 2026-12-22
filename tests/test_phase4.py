import json
import tempfile
import unittest
from dataclasses import replace
from decimal import Decimal as D

from practice import learning, paper
from practice.capital import balance, pair_cost, size
from practice.charts import analyze, bars
from practice.ledger import UNIT, Ledger
from practice.risk import command, config
from practice.stream import Tape
from tests.samples import depth, m


class Data(unittest.TestCase):
    def test_causal_bars(self):
        pts = [(t, D(t - 290) / 200) for t in range(300, 374, 5)]
        f = analyze(pts, 370, dict(momentum=D(".1")), {})
        self.assertEqual(f["charts"]["10"]["rsi"], 100)
        self.assertIsNone(f["charts"]["30"]["ema"])
        self.assertIsNone(f["vwap"])
        self.assertEqual(bars(pts, 10, 370)[-1][-1], D(".375"))
        self.assertEqual(bars(pts, 10, 400), [])

    def test_stream(self):
        s = Tape(m)
        event = dict(
            market=m.cid,
            asset_id=m.up,
            timestamp=350000,
            event_type="last_trade_price",
            price=".5",
            size=5,
            side="SELL",
        )
        s.receive(event, 351)
        s.receive(event, 351)
        s.receive(
            dict(
                topic="crypto_prices_chainlink",
                payload=dict(timestamp=350000, value=101, symbol="btc/usd"),
            ),
            351,
        )
        snap = s.snapshot(352, 100)
        self.assertEqual(snap["distance"], D(".01"))
        self.assertEqual(len(snap["trades"]), 1)
        self.assertEqual(analyze([], 352, {}, snap)["flow"], -1)
        self.assertNotIn("trades", s.snapshot(360, 100))
        self.assertTrue(s.wake.is_set())
        for bad in [
            dict(timestamp=349000),
            dict(timestamp=355000),
            dict(asset_id="wrong"),
            dict(market="other"),
        ]:
            with self.assertRaises(ValueError):
                s.receive(event | bad, 351)


class Learning(unittest.TestCase):
    def test_trained_and_held_out(self):
        rows = [([1.0, (-1.0) ** i], 0.5, int(i % 2 == 0)) for i in range(180)]
        self.assertNotIn(
            "up",
            learning.predict(learning.fit(rows[:119], rows[-60:]), [1.0, 1.0], 0.5),
        )
        model = learning.fit(rows[:120], rows[120:])
        p = learning.predict(model, [1.0, 1.0], 0.5)
        self.assertLess(p["validation_brier"], 0.25)
        self.assertGreater(p["up"], D(".5"))
        self.assertEqual(set(p["predictions"]), {"sgd", "batch"})
        self.assertEqual(learning.fit(rows[:120], rows[120:]), model)

    def test_purge(self):
        with tempfile.TemporaryDirectory() as home, Ledger(home + "/db").tx() as db:
            for i in range(190):
                start = -i * 300
                db.execute(
                    "insert into lab_samples values(?,?,?,?,?,?,?,?,?)",
                    (
                        str(i),
                        "btc",
                        start,
                        0,
                        learning.VERSION,
                        start + 15,
                        "[1]",
                        ".5",
                        "{}",
                    ),
                )
                db.execute(
                    "insert into outcomes values(?,?,?,?)",
                    (str(i), "UP", start + 301 if i else 360, "fixture"),
                )
            train, val = learning.history(db, m, 0, 350)
            self.assertEqual((len(train), len(val)), (128, 60))
            self.assertFalse(learning.history(db, m, 1, 350)[0])


class Capital(unittest.TestCase):
    def setUp(self):
        self.a = dict(cash=100 * UNIT, slots=0, exposure=0, loss=0, dd=0, assets={})
        self.c = config(dict(per_order="4", per_asset="4"))

    def propose(self, **overrides):
        args = dict(
            a=self.a,
            c=self.c,
            asset="btc",
            price=D(".2"),
            rate=m.fee,
            lower=D(".5"),
            uncertainty=D(".1"),
            rms=D(".01"),
            depth=D(40),
            latency=400,
            capacities=[4 * UNIT] * 40,
        )
        return size(**(args | overrides))

    def test_kelly(self):
        result = self.propose()
        self.assertTrue(UNIT < result["amount"] <= 2500000)
        self.assertLess(
            self.propose(a=self.a | dict(slots=1))["amount"], result["amount"]
        )
        self.assertLessEqual(
            self.propose(a=self.a | dict(loss=4 * UNIT))["amount"], UNIT
        )
        self.assertEqual(self.propose(c=config({"per_order": "1"}))["amount"], UNIT)
        self.assertGreater(self.propose(c=config({}))["amount"], UNIT)
        for values in (
            dict(a=self.a | dict(cash=UNIT)),
            dict(lower=D(".2")),
            dict(latency=2001),
            dict(capacities=[]),
            dict(capacities=[0] * 30),
            dict(uncertainty=D(".95")),
            dict(depth=D(2)),
            dict(a=self.a | dict(dd=10 * UNIT)),
        ):
            self.assertEqual(self.propose(**values)["amount"], 0)
        with self.assertRaises(ValueError):
            self.propose(lower=D("NaN"))

    def test_pair_not_atomic(self):
        b = replace(depth(price=40, size=20), minimum=D(5))
        r = pair_cost(m, b, b, self.c)
        self.assertTrue(r["candidate"])
        self.assertFalse(r["executable"])


class Venue(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Ledger(tmp.name + "/db")
        self.c = config(dict(per_order="2"))
        command(self.store, "SAVE", self.c)
        command(self.store, "RUN")
        self.p = dict(
            ready=True,
            train=121,
            validation=60,
            up=D(".8"),
            down=D(".2"),
            low=D(".7"),
            high=D(".9"),
        )
        self.ev = dict(
            prediction=self.p, size=dict(amount=2 * UNIT, fill_lower=D(".75"))
        )

    def pair(self, now, price=10, size=200):
        return {
            s: replace(
                depth(s, price if s == "UP" else 101 - price, size=size, now=now),
                minimum=D(5),
            )
            for s in ["UP", "DOWN"]
        }

    def buy(self, db):
        return paper.propose(
            db, m, self.pair(350), self.c, 2, 350, "adaptive", "UP", 2 * UNIT, self.ev
        )

    def test_delayed(self):
        with self.store.tx() as db:
            self.assertEqual(self.buy(db), "PENDING")
            self.assertNotEqual(self.buy(db), "PENDING")
            paper.advance(db, m, self.pair(350), self.c, 2, 350)
            self.assertEqual(balance(db, "adaptive", 350)["exposure"], 2 * UNIT)
            paper.advance(db, m, self.pair(355, 13), self.c, 2, 355)
            self.assertEqual(
                db.execute("select state from lab_orders").fetchone()[0], "REJECTED"
            )
            self.assertEqual(balance(db, "adaptive", 356)["exposure"], 0)
            self.assertEqual(db.execute("select count(*) from orders").fetchone()[0], 0)

    def test_partial_sale_and_settlement(self):
        with self.store.tx() as db:
            self.buy(db)
            paper.advance(db, m, self.pair(355, 10, 12), self.c, 2, 355)
            self.assertEqual(
                db.execute("select state from lab_orders").fetchone()[0], "PARTIAL"
            )
            f = dict(remaining=230, momentum=D("-.1"), rms=D(".02"), imbalance=D("-.3"))
            p = self.p | dict(up=D(".2"), down=D(".8"), low=D(".1"), high=D(".3"))
            self.assertEqual(
                paper.monitor(db, m, self.pair(370, 51), p, f, self.c, 2, 370),
                "Venda proposta",
            )
            for t in [375, 380]:
                paper.advance(db, m, self.pair(t, 51), self.c, 2, t)
            r = db.execute("select * from lab_orders").fetchone()
            self.assertEqual(r["sold"], 10 * UNIT)
            db.execute(
                "insert into outcomes values(?,?,?,?)", (m.cid, "UP", 609, "test")
            )
            a = balance(db, "adaptive", 610)
            self.assertEqual(a["exposure"], 0)
            self.assertEqual(a["cash"], 102 * UNIT + r["credit"] - r["spent"])

    def test_block_and_recovery(self):
        with self.store.tx() as db:
            self.buy(db)
        command(self.store, "KILL")
        self.store.recover()
        with self.store.tx() as db:
            self.assertEqual(
                db.execute("select state from lab_orders").fetchone()[0], "CANCELLED"
            )
            self.assertEqual(
                db.execute("select mode from control").fetchone()[0], "KILL"
            )
            with self.assertRaises(ValueError):
                self.buy(db)
            self.assertEqual(balance(db, "adaptive", 380)["cash"], 100 * UNIT)

    def test_two_workers_one_reservation(self):
        from concurrent.futures import ThreadPoolExecutor

        def submit(_):
            with self.store.tx() as db:
                return self.buy(db)

        with ThreadPoolExecutor(4) as pool:
            self.assertEqual(list(pool.map(submit, range(4))).count("PENDING"), 1)
        self.store.recover()
        with self.store.tx() as db:
            self.assertEqual(
                db.execute("select state from lab_orders").fetchone()[0], "CANCELLED"
            )

    def test_model_to_fill(self):
        from unittest.mock import patch

        from practice.lab import Lab
        from practice.metrics import compare
        from practice.quant import features

        f = features(
            m,
            *self.pair(350).values(),
            [(335, D(".095")), (340, D(".095")), (345, D(".095"))],
            350,
        )
        x = learning.vector(f, analyze([(350, D(".095"))], 350, f, {}), D(".095"))
        with self.store.tx() as db:
            for i in range(190):
                start = -i * 300
                db.execute(
                    "insert into lab_samples values(?,?,?,?,?,?,?,?,?)",
                    (
                        str(i),
                        "btc",
                        start,
                        0,
                        learning.VERSION,
                        start + 50,
                        json.dumps(x),
                        ".095",
                        json.dumps(
                            dict(
                                prediction=dict(reason="fixture"),
                                signals={},
                                decisions=dict(adaptive="ABSTER"),
                                offers={},
                                chart={},
                                errors={},
                                latency_ms=10,
                            )
                        ),
                    ),
                )
                db.execute(
                    "insert into outcomes values(?,?,?,?)",
                    (str(i), "UP" if i % 3 == 0 else "DOWN", start + 301, "test"),
                )
                db.execute(
                    "insert into lab_trials values(?,?,?,?,?,?,?,?,?,?)",
                    (
                        str(i),
                        "btc",
                        0,
                        "UP",
                        1,
                        start + 15,
                        start + 15,
                        ".12",
                        start + 20,
                        20 * UNIT,
                    ),
                )
        lab = Lab(self.store)
        for now in [350, 355]:
            with patch("time.time", return_value=now):
                lab.process(
                    m,
                    *self.pair(now).values(),
                    now,
                    self.c,
                    2,
                    f,
                    dict(prior=D(".095"), horizon=0, up=D(".095")),
                    "UP",
                    "ABSTER",
                    now == 350,
                    None,
                    None,
                    500,
                    True,
                )
        with self.store.tx() as db:
            data = json.loads(
                db.execute(
                    "select data from lab_samples where cid=?", (m.cid,)
                ).fetchone()[0]
            )
            self.assertEqual(
                data["decisions"]["adaptive"], "PENDING", data["offers"]["UP"]
            )
            r = db.execute(
                "select * from lab_orders where strategy='adaptive'"
            ).fetchone()
            self.assertTrue(UNIT < r["budget"] <= 2 * UNIT)
            self.assertEqual(r["state"], "FILLED")
            self.assertEqual(db.execute("select count(*) from orders").fetchone()[0], 0)
            self.assertFalse(compare(db, 356)["paired_scores"])
            db.execute(
                "insert into outcomes values(?,?,?,?)", (m.cid, "DOWN", 605, "fixture")
            )
            metrics = compare(db, 606)
            self.assertAlmostEqual(
                metrics["paired_scores"]["btc"]["0"]["consensus"]["brier"], 0.095**2
            )
            self.assertEqual(metrics["shadow"]["adaptive"]["all"]["profit_factor"], 0)
            self.assertEqual(
                metrics["shadow"]["adaptive"]["btc"]["mean_net_micro"], -r["spent"]
            )
            self.assertEqual(metrics["shadow"]["v2_signal"]["all"]["filled"], 1)
            self.assertEqual(metrics["shadow"]["phase3_signal"]["all"]["filled"], 0)

    def test_correlation(self):
        from practice.capital import correlations

        with self.store.tx() as db:
            for i in range(70):
                for asset in ("btc", "eth"):
                    cid = asset + str(i)
                    db.execute(
                        "insert into lab_samples values(?,?,?,?,?,?,?,?,?)",
                        (
                            cid,
                            asset,
                            -i * 300,
                            0,
                            learning.VERSION,
                            -i * 300 + 20,
                            "[]",
                            ".5",
                            "{}",
                        ),
                    )
                    db.execute(
                        "insert into outcomes values(?,?,?,?)",
                        (cid, "UP" if i % 2 else "DOWN", 320, "test"),
                    )
            self.assertEqual(correlations(db, "btc", ["eth"], 350)["eth"]["phi"], 1)
            self.assertEqual(correlations(db, "btc", ["eth"], 310)["eth"]["n"], 0)

    def test_reconnect(self):
        from contextlib import contextmanager
        from unittest.mock import patch

        attempts = []
        tape = Tape(m)

        class WS:
            def send(self, msg):
                attempts.append(msg)

            def recv(self, timeout):
                if len(attempts) == 1:
                    raise TimeoutError()
                tape.closed.set()
                return json.dumps(
                    dict(
                        market=m.cid, asset_id=m.up, timestamp=349000, event_type="book"
                    )
                )

        @contextmanager
        def connect(url, **kw):
            yield WS()

        with patch("time.time", return_value=350), patch.object(tape.closed, "wait"):
            tape.run(connect, "market")
        self.assertEqual(len(attempts), 2)
        self.assertEqual(tape.snapshot(350, None)["source"], "HTTP+WS")
        self.assertEqual(tape.snapshot(360, None)["source"], "HTTP")

    def test_expiry_preserves_reason(self):
        with self.store.tx() as db:
            self.buy(db)
            paper.sweep(db, 363)
            r = db.execute("select * from lab_orders").fetchone()
            self.assertEqual(r["state"], "EXPIRED")
            self.assertIn("prediction", json.loads(r["reason"])["evidence"])
            self.assertEqual(balance(db, "adaptive", 363)["slots"], 0)

    def test_event_refresh(self):
        from unittest.mock import patch

        from practice.lab import Lab

        lab = Lab(self.store)
        tape = Tape(m)
        tape.wake.set()
        with self.store.tx() as db:
            self.buy(db)
        with (
            patch("practice.lab.underlying.live_reference", return_value=D(100)),
            patch("time.time", return_value=355),
            patch("practice.lab.book", side_effect=lambda market, s: self.pair(355)[s]),
            patch.object(tape.closed, "wait", side_effect=lambda _: tape.closed.set()),
        ):
            lab.refresh(tape)
        with self.store.tx(False) as db:
            self.assertEqual(
                db.execute("select state from lab_orders").fetchone()[0], "FILLED"
            )
            self.assertEqual(db.execute("select count(*) from orders").fetchone()[0], 0)

    def test_exit_veto_replay(self):
        with self.store.tx() as db:
            self.buy(db)
            paper.advance(db, m, self.pair(355), self.c, 2, 355)
            f = dict(remaining=230, momentum=D("-.1"), rms=D(".02"), imbalance=D("-.3"))
            p = self.p | dict(up=D(".2"), down=D(".8"), low=D(".1"), high=D(".3"))
            paper.monitor(db, m, self.pair(370, 51), p, f, self.c, 2, 370)
            paper.advance(db, m, self.pair(375, 41), self.c, 2, 375)
            paper.advance(db, m, self.pair(380, 51), self.c, 2, 380)
            self.assertEqual(db.execute("select sold from lab_orders").fetchone()[0], 0)

    def test_metrics(self):
        from practice.metrics import Portfolio

        stats = Portfolio()
        stats.net = [2, -1] * 20
        stats.cashflows = list(enumerate(stats.net))
        r = stats.summarize()
        self.assertEqual(r["profit_factor"], 2)
        self.assertEqual(r["mean_net_micro"], 0.5)
        self.assertEqual(r["max_drawdown_micro"], 1)
        self.assertGreater(r["net_over_std"], 0)
