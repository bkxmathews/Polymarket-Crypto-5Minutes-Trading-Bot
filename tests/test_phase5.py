"""Deterministic fixtures, not performance data."""

from dataclasses import replace
from decimal import Decimal as D
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from practice import adaptive, charts, exits, paper, quant, metrics
from practice.engine import Engine
from practice.ledger import Ledger, UNIT
from practice.risk import command, config, account, control
from practice.stream import Tape
from tests.samples import m, depth, gamma


def pair(t=350, price=50):
    return [
        replace(depth(s, p, size=100, now=t), minimum=D(5))
        for s, p in (("UP", price), ("DOWN", 101 - price))
    ]


class Rules(unittest.TestCase):
    def test_market_opening(self):
        from practice.market import contract

        with self.assertRaisesRegex(ValueError, "Abertura"):
            contract(gamma() | dict(eventStartTime="1970-01-01T00:10:00Z"), "btc", 300)

    def test_book_not_universal(self):
        b = pair()[0]
        for minimum in ("1", "3.007", "5", "11"):
            book = replace(b, minimum=D(minimum))
            result = adaptive.plan_limit(book, D(".5"), m.fee, 4 * UNIT, 0)
            self.assertGreaterEqual(result["required"], D(minimum) * UNIT)
            self.assertLess(result["required"], D(minimum) * UNIT + adaptive.LOT)
        with self.assertRaises(ValueError):
            adaptive.plan_limit(depth(), D(".5"), m.fee, UNIT, 0)
        with self.assertRaises(ValueError):
            adaptive.plan_limit(b, D(".501"), m.fee, UNIT, UNIT)

    def test_marketability_floor_and_fees(self):
        b = pair()[0]
        p = adaptive.plan_limit(b, D(".10"), m.fee, UNIT, UNIT)
        self.assertEqual(p["required"], 10 * UNIT)
        self.assertLess(p["requested"], p["required"])
        self.assertEqual(adaptive.charge(5 * UNIT, D(".2"), D(".05")), (UNIT, 40000))
        self.assertEqual(adaptive.charge(10000, D(".333"), D(".05")), (3330, 112))
        self.assertEqual(adaptive.charge(10000, D(".5"), D(0)), (5000, 0))
        self.assertEqual(
            adaptive.plan_limit(b, D(".50"), m.fee, 4 * UNIT, UNIT)["min_budget"],
            2562500,
        )

    def test_partial_at_limit_no_repricing(self):
        b = replace(pair()[0], asks=((D(".49"), D("1.239")), (D(".51"), D("99"))))
        state, fills = adaptive.fill_limit(b, D(".5"), m.fee, 3 * UNIT, 5 * UNIT)
        self.assertEqual((state, fills[0][1]), ("PARTIAL", 1230000))
        self.assertEqual(
            adaptive.fill_limit(b, D(".48"), m.fee, 3 * UNIT, 5 * UNIT),
            ["REJECTED", []],
        )
        with self.assertRaises(ValueError):
            adaptive.fill_limit(b, D(".50"), m.fee, UNIT, 5 * UNIT)

    def test_underlying_never_replaced(self):
        tape = Tape(m)
        for t in range(300, 361, 5):
            tape.receive(
                dict(
                    topic="crypto_prices_chainlink",
                    payload=dict(timestamp=t * 1000, value=10000 + t, symbol="btc/usd"),
                ),
                t,
            )
        real = charts.underlying(tape.snapshot(360, 10000), 360)
        self.assertEqual(real["trend"], 1)
        self.assertEqual(real["charts"]["10"]["last"][-1], 10355)
        self.assertIsNone(charts.underlying(tape.snapshot(370, None), 370)["trend"])
        self.assertIsNone(charts.underlying(tape.snapshot(359, None), 359)["source"])

    def test_settings(self):
        for k in ("risk_fraction", "lab_fraction", "kelly", "depth_fraction", "edge"):
            for v in ("0", "NaN", "-1", "1.5"):
                with self.assertRaises(ValueError):
                    config({k: v})
        self.assertEqual(config({}, stored=True)["per_order"], "1")
        self.assertEqual(
            config({"per_order": "1", "price": ".65"}, stored=True)["price"], ".65"
        )


class Prospective(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.s = Ledger(Path(d.name) / "test")
        self.c = config(dict(adaptive_exit=True))
        command(self.s, "SAVE", self.c)
        command(self.s, "RUN")
        self.feat = dict(
            rms=D(0), momentum=D(0), imbalance=D(0), remaining=250, observations=4
        )

    def seed(self, winner="UP", prior=".495", price=50):
        with self.s.tx() as db:
            for n in range(130):
                t = 300 - (n + 1) * 300
                cid = str(n)
                db.execute(
                    "insert into forecasts values(?,?,?,?,?,?,?,?,?,?)",
                    (
                        cid,
                        0,
                        quant.VERSION,
                        "{}",
                        "btc",
                        t,
                        t + 50,
                        int(D(prior) * 10),
                        prior,
                        json.dumps(dict(forecast=dict(prior=prior))),
                    ),
                )
                db.execute(
                    "insert into outcomes values(?,?,?,?)",
                    (cid, winner, t + 301, "fixture"),
                )
                for side, p in (("UP", price), ("DOWN", 101 - price)):
                    db.execute(
                        "insert into lab_trials values(?,?,?,?,?,?,?,?,?,?)",
                        (
                            cid,
                            "btc",
                            0,
                            side,
                            p // 10,
                            t + 10,
                            t + 10,
                            ".99",
                            t + 15,
                            20 * UNIT,
                        ),
                    )

    def pick(self, price=50, **changes):
        up, down = pair(price=price)
        with self.s.tx(False) as db:
            p = quant.predict(db, m, up, down, 350)
            return adaptive.choose(
                db,
                m,
                up,
                down,
                p | changes,
                self.feat,
                self.c,
                2,
                350,
                account(db, 350),
                100,
                {},
            )

    def test_down_uses_down_token(self):
        self.seed("DOWN")
        i, detail = self.pick()
        self.assertEqual((i.side, i.token), ("DOWN", m.down))
        self.assertGreater(detail["offers"]["DOWN"]["lower_ev"], 0)
        self.assertIsNone(self.pick(beats_market=False)[0])
        self.assertIsNone(self.pick(high=D(".9"))[0])

    def test_beyond_old_ceiling_and_no_chasing(self):
        self.seed(price=70, prior=".695")
        i, _ = self.pick(70)
        self.assertEqual(i.side, "UP")
        self.assertGreater(i.cap, D(".65"))
        self.assertGreater(i.budget, UNIT)
        self.assertLessEqual(i.budget, 4 * UNIT)
        self.c["price"] = ".65"
        self.assertIsNone(self.pick(70)[0])
        self.c["price"] = ".99"
        self.c["daily"] = "1"
        self.assertIsNone(self.pick(70)[0])

    def test_temporal_and_no_cheap_contract_exception(self):
        self.assertIsNone(self.pick(10)[0])
        self.seed()
        with self.s.tx() as db:
            db.execute("update outcomes set observed=400")
        self.assertIsNone(self.pick()[0])

    def test_engine_limit_fill_lab_and_sale(self):
        self.seed()
        e = Engine(self.s)
        e.lab.connect = None
        e.history["btc"] = (
            (m.cid, 2),
            [(335, D(".495")), (340, D(".495")), (345, D(".495"))],
        )
        e.last_stamp["btc"] = 345
        now = [350]

        def read(market, side):
            return pair(now[0])[int(side == "DOWN")]

        with (
            patch(
                "practice.engine.get",
                return_value=gamma() | dict(outcomePrices=[".5", ".5"]),
            ),
            patch("practice.engine.book", side_effect=read),
            patch("time.time", side_effect=lambda: now[0]),
            patch(
                "practice.engine.time.sleep",
                side_effect=lambda _: now.__setitem__(0, 350.5),
            ),
        ):
            e.scan("btc", "RUN", self.c, 2)
        with self.s.tx() as db:
            r = db.execute("select * from portfolio_v3").fetchone()
            self.assertIsNotNone(
                r, db.execute("select data from decisions").fetchone()[0]
            )
            self.assertEqual(r["state"], "FILLED")
            self.assertEqual(r["qty"] % adaptive.LOT, 0)
            self.assertLessEqual(r["spent"], r["budget"])
            shadow = db.execute(
                "select * from lab_orders where strategy='phase5'"
            ).fetchone()
            self.assertIsNotNone(
                shadow, list(map(tuple, db.execute("select * from events")))
            )
            self.assertEqual(shadow["state"], "PENDING")
            paper.advance(db, m, dict(zip(("UP", "DOWN"), pair(355))), self.c, 2, 355)
            comparison = metrics.compare(db, 355)["comparison"]
            self.assertEqual(comparison["phase5"]["filled"], 1)
            self.assertEqual(comparison["v2_signal"]["filled"], 0)
            pos = exits.position(db, m.cid)
        p = dict(
            up=D(".2"),
            down=D(".8"),
            low=D(".1"),
            high=D(".3"),
            validated=True,
            beats_market=True,
            train=100,
            validation=40,
            version=quant.VERSION,
            at=370,
        )
        feat = self.feat | dict(momentum=D("-.1"), imbalance=D("-.5"), remaining=230)
        b = pair(370)[0]
        proposal = exits.plan(pos, m, b, p, feat, self.c, 370)
        self.assertEqual(proposal["decision"], "VENDER")
        self.assertEqual(
            exits.plan(pos, m, b, p | dict(beats_market=False), feat, self.c, 370)[
                "decision"
            ],
            "MANTER",
        )
        latest = replace(b, stamp=371, bids=((D(".49"), D("2")),))
        sale = exits.execute(self.s, m, latest, p, feat, 2, proposal, b, 371)
        self.assertEqual(sale["sold"], 2 * UNIT)
        self.assertEqual(sale["net"], 980000 - sale["charge"])
        from tools.audit_positions import audit

        record = list(audit(Path(self.s.path)))[0]
        self.assertTrue(record["identity"])
        self.assertEqual(record["sold"], 2)
        self.s.recover()
        with self.s.tx(False) as db:
            self.assertEqual(control(db)[0], "PAUSE")
            self.assertEqual(db.execute("select count(*) from orders").fetchone()[0], 1)
            self.assertEqual(db.execute("pragma integrity_check").fetchone()[0], "ok")
