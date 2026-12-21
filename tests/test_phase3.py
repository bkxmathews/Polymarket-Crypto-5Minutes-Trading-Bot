from contextlib import closing
import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from decimal import Decimal as D
from unittest.mock import patch

from practice import exits, quant, underlying
from practice.engine import Engine
from practice.ledger import Ledger, Intent, UNIT, SCHEMA
from practice.research import report
from practice.risk import account, command, config
from practice.settlement import settle
from tests.samples import m, depth, gamma


def resolution():
    return dict(
        condition_id=m.cid,
        market_slug=m.slug,
        closed=True,
        tokens=[
            dict(token_id=m.token(s), outcome=s, winner=s == "DOWN")
            for s in ["UP", "DOWN"]
        ],
    )


class Phase3(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = tmp.name + "/db"
        self.s = Ledger(self.path)
        self.up = replace(depth(price=10, size=20), minimum=D(5))
        self.down = replace(depth("DOWN", 91), minimum=D(5))
        self.c = config(dict(adaptive_exit=True))

    def buy(self, ask=None):
        command(self.s, "SAVE", self.c)
        command(self.s, "RUN")
        i = Intent(m, "UP", "11", UNIT, D(".15"), 350, 2)
        self.oid = self.s.reserve(
            i,
            350,
            dict(
                entry_probability=".85",
                entry_validated=True,
                entry_model=quant.VERSION,
                first_ask=".13",
            ),
        )
        self.s.ack(self.oid)
        return self.s.match(self.oid, ask or self.up, 350)

    def test_previous_schema_and_fixed_stake(self):
        path = self.path + "old"
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript(SCHEMA)
            db.execute(
                "insert into control values(1,'RUN',?,10)",
                (json.dumps(dict(stake="2", per_order="2")),),
            )
        s = Ledger(path)
        s.recover()
        with self.assertRaises(ValueError):
            command(s, "RUN")
        with self.assertRaises(ValueError):
            command(s, "SAVE", dict(stake="2", per_order="2"))
        with self.assertRaises(ValueError):
            config(dict(adaptive_exit="true"))
        command(s, "SAVE", {})
        command(s, "RUN")
        Ledger(path).recover()

    def test_android_loss(self):
        self.assertEqual(self.buy(), "FILLED")
        self.assertTrue(settle(self.s, self.oid, 601, lambda _: resolution()))
        with self.s.tx(False) as db:
            self.assertEqual(
                tuple(db.execute("select qty,fees,pnl from portfolio_v3").fetchone()),
                (9569358, 43063, -999999),
            )
            r = report(db, 602)
            self.assertEqual(r["by_asset_and_price"]["btc_1"]["pnl_micro"], -999999)
            self.assertEqual(r["fill_rate"], 1)

    def test_android_price_jump(self):
        self.assertEqual(self.buy(replace(depth(price=16), minimum=D(5))), "REJECTED")
        with self.s.tx(False) as db:
            r = report(db, 350)
            self.assertEqual(r["fill_rate"], 0)
            self.assertIn("0.16 > limite 0.15", str(r["rejected_or_cancelled"]))
            self.assertEqual(account(db, 350)["cash"], 100 * UNIT)

    def test_shadow_not_cheap(self):
        with self.s.tx(False) as db:
            p = quant.predict(db, m, self.up, self.down, 350)
        offers = {
            s: quant.opportunity(m, b, s, p, self.c)
            for s, b in [("UP", self.up), ("DOWN", self.down)]
        }
        self.assertLess(offers["UP"]["ev"], 0)
        self.assertEqual(
            quant.review(m, self.up, self.down, 350, self.c, p, offers), "ABSTER"
        )
        with self.assertRaises(ValueError):
            quant.review(
                m, self.up, self.down, 350, self.c, p | dict(up=D(".8")), offers
            )
        self.assertEqual(
            quant.opportunity(
                m, replace(depth(price=20), minimum=D(5)), "UP", p, self.c
            )["reason"],
            "quantidade insuficiente",
        )
        p.update(
            up=D(".35"),
            down=D(".65"),
            low=D(".22"),
            high=D(".45"),
            validated=True,
            train=80,
            validation=40,
        )
        offers = {
            s: quant.opportunity(m, b, s, p, self.c)
            for s, b in [("UP", self.up), ("DOWN", self.down)]
        }
        self.assertEqual(
            quant.review(m, self.up, self.down, 350, self.c, p, offers), "UP"
        )

    def test_chronology(self):
        with self.s.tx() as db:
            for n in range(130):
                t = 300 - (n + 1) * 300
                cid = str(n)
                db.execute(
                    "insert into forecasts values(?,?,?,?,?,?,?,?,?,?)",
                    (cid, 0, quant.VERSION, "{}", "btc", t, t + 50, 0, ".095", "{}"),
                )
                db.execute(
                    "insert into outcomes values(?,?,?,?)",
                    (cid, "UP" if n % 2 else "DOWN", 400, "test"),
                )
            self.assertEqual(quant.predict(db, m, self.up, self.down, 350)["train"], 0)
            db.execute("update outcomes set observed=300-300*cast(cid as integer)+1")
            p = quant.predict(db, m, self.up, self.down, 350)
            self.assertEqual(p["train"], 89)
            self.assertTrue(p["validated"])
            self.assertEqual(p["validation"], 40)

    def test_shadow_labels_no_purchase(self):
        engine = Engine(self.s)
        for t in range(350, 354):
            with (
                patch("time.time", return_value=t),
                patch(
                    "practice.engine.get",
                    return_value=gamma() | dict(outcomePrices=[".9", ".1"]),
                ),
                patch(
                    "practice.engine.book",
                    side_effect=lambda m, s: replace(
                        self.up if s == "UP" else self.down, stamp=t
                    ),
                ),
            ):
                engine.scan("btc", "PAUSE", self.c, 0)
        with self.s.tx(False) as db:
            d = json.loads(
                db.execute("select data from decisions order by id desc").fetchone()[0]
            )
            self.assertEqual([x["agent"] for x in d["agents"]], [1, 2, 3, 4, 5, 8])
            self.assertTrue(all("elapsed_us" in x for x in d["agents"]))
            self.assertEqual(report(db, 400)["pending_markets"], 1)
        with (
            patch("practice.engine.get", return_value=resolution()),
            patch("time.time", return_value=602),
        ):
            engine.label(m)
            engine.label(m)
        with self.s.tx(False) as db:
            r = report(db, 603)
            self.assertEqual(r["orders"], 0)
            self.assertEqual(r["horizons"]["0"]["n"], 1)
            self.assertAlmostEqual(r["horizons"]["0"]["brier"], 0.095**2)
            self.assertEqual(r["horizons"]["0"]["accuracy"], 1)
            self.assertIsNone(r["horizons"]["1"]["accuracy"])

    def prepare(self, full=False):
        self.buy()
        with self.s.tx(False) as db:
            self.pos = exits.position(db, m.cid)
        self.p = dict(
            at=370,
            version=quant.VERSION,
            up=D(".25"),
            down=D(".75"),
            low=D(".2"),
            high=D(".3"),
            validated=True,
            train=80,
            validation=40,
        )
        self.f = dict(
            remaining=230,
            observations=4,
            momentum=D("-.10"),
            rms=D(".01"),
            imbalance=D("-.2"),
        )
        self.b = replace(
            depth(price=51, now=370),
            minimum=D(5),
            bids=((D(".50"), D(10 if full else 2)), (D(".49"), D(1)), (D(".4"), D(10))),
        )
        self.plan = exits.plan(self.pos, m, self.b, self.p, self.f, self.c, 370)
        self.assertEqual(self.plan["decision"], "VENDER")

    def sell(self, b=None):
        return exits.execute(
            self.s,
            m,
            b or replace(self.b, stamp=371),
            self.p,
            self.f,
            2,
            self.plan,
            self.b,
            371,
        )

    def test_partial_race_restart(self):
        self.prepare()

        def run(_):
            try:
                return self.sell()
            except ValueError:
                return None

        with ThreadPoolExecutor(4) as pool:
            receipts = [r for r in pool.map(run, range(4)) if r]
        self.assertEqual(len(receipts), 1)
        sale = receipts[0]
        self.assertEqual(sale["sold"], 3000000)
        self.assertEqual(sale["net"], 1490000 - 37500 + 5)
        s = Ledger(self.path)
        s.recover()
        with s.tx(False) as db:
            a = account(db, 372)
            self.assertEqual(a["slots"], 1)
            self.assertEqual(a["cash"], 100 * UNIT - 999999 + sale["net"])
        self.assertTrue(settle(s, self.oid, 605, lambda _: resolution()))
        self.assertFalse(settle(s, self.oid, 606, lambda _: resolution()))
        s.recover()
        with s.tx(False) as db:
            a = account(db, 606)
            self.assertEqual(a["pnl"], sale["net"] - 999999)
            self.assertEqual(a["slots"], 0)
            self.assertEqual(a["loss"], 999999 - 999999 * 3000000 // 9569358)

    def test_full_exit_then_win(self):
        self.prepare(True)
        sale = self.sell()
        with self.s.tx(False) as db:
            self.assertEqual(account(db, 372)["slots"], 0)
            self.assertEqual(account(db, 372)["pnl"], sale["net"] - 999999)
        raw = resolution()
        for t in raw["tokens"]:
            t["winner"] = not t["winner"]
        settle(self.s, self.oid, 605, lambda _: raw)
        self.s.recover()
        with self.s.tx(False) as db:
            self.assertEqual(account(db, 610)["pnl"], sale["net"] - 999999)

    def test_exit_veto(self):
        self.prepare()
        for b in [
            self.b,
            replace(depth(price=46, now=371), minimum=D(5)),
            replace(self.b, stamp=371, token="22"),
        ]:
            with self.assertRaises(ValueError):
                self.sell(b)
        for p in [self.p | dict(validated=False), self.p | dict(high=D(".55"))]:
            self.assertEqual(
                exits.plan(self.pos, m, self.b, p, self.f, self.c, 370)["decision"],
                "MANTER",
            )
        command(self.s, "KILL")
        with self.assertRaises(ValueError):
            self.sell()
        with self.s.tx(False) as db:
            self.assertEqual(db.execute("select count(*) from sales").fetchone()[0], 0)

    def test_underlying_closed_only(self):
        raw = dict(
            slug=m.slug,
            closed=False,
            endDate=gamma()["endDate"],
            eventMetadata=dict(priceToBeat=100, finalPrice=101),
        )
        with patch("practice.underlying.get", return_value=raw):
            with self.assertRaises(ValueError):
                underlying.previous("btc", 600)
            raw["closed"] = True
            self.assertEqual(underlying.previous("btc", 600)["change"], D(".01"))

    def test_engine_sells_only_when_enabled(self):
        self.prepare()
        engine = Engine(self.s)
        engine.history["btc"] = (
            (m.cid, 2),
            [(350, D(".65")), (355, D(".60")), (360, D(".55"))],
        )
        engine.last_stamp["btc"] = 360

        def books(market, side):
            if side == "DOWN":
                return replace(depth("DOWN", 50, now=370), minimum=D(5))
            return replace(
                self.b,
                asks=((D(".51"), D(20)),),
                stamp=370 if next(calls) == 0 else 370.5,
            )

        calls = iter([0, 1])
        with (
            patch("time.time", return_value=370.6),
            patch(
                "practice.engine.get",
                return_value=gamma() | dict(outcomePrices=[".5", ".5"]),
            ),
            patch("practice.engine.book", side_effect=books),
            patch("practice.engine.time.sleep"),
            patch(
                "practice.quant.predict",
                return_value=self.p
                | dict(at=370.6, horizon=0, band=5, prior=D(".505")),
            ),
        ):
            engine.scan("btc", "RUN", self.c, 2)
        with self.s.tx(False) as db:
            d = json.loads(
                db.execute("select data from decisions order by id desc").fetchone()[0]
            )
            self.assertEqual(
                [x["agent"] for x in d["agents"]], [1, 2, 3, 4, 5, 8, 6, 7], d["reason"]
            )
            self.assertEqual(
                db.execute("select sold from sales").fetchone()[0], 3000000
            )
            self.assertEqual(db.execute("select count(*) from orders").fetchone()[0], 1)

    def test_sale_disabled_or_stale(self):
        self.prepare()
        with self.assertRaises(ValueError):
            exits.execute(
                self.s,
                m,
                replace(self.b, stamp=375),
                self.p,
                self.f,
                2,
                self.plan,
                self.b,
                375,
            )
        command(self.s, "PAUSE")
        command(self.s, "SAVE", {})
        command(self.s, "RUN")
        with self.assertRaises(ValueError):
            exits.execute(
                self.s,
                m,
                replace(self.b, stamp=371),
                self.p,
                self.f,
                5,
                self.plan,
                self.b,
                371,
            )
        with self.s.tx(False) as db:
            self.assertFalse(db.execute("select * from sales").fetchone())

    def test_fallback_telemetry(self):
        e = Engine(self.s)
        with patch(
            "practice.underlying.previous", side_effect=[ValueError(), {"end": 300}]
        ):
            e.observe("btc", 600)
        with self.s.tx(False) as db:
            a = json.loads(
                db.execute(
                    "select detail from events where kind='UNDERLYING'"
                ).fetchone()[0]
            )["agents"][0]
            self.assertIn("fallback", a)
            self.assertEqual(a["value"]["end"], 300)

    def test_tampered_sale_blocks_recovery(self):
        self.prepare()
        self.sell()
        with self.s.tx() as db:
            db.execute("update sales set net=net+1")
        with self.assertRaisesRegex(ValueError, "Recibo"):
            self.s.recover()

    def test_feature_acceleration(self):
        f = quant.features(
            m, self.up, self.down, [(348, D(".065")), (349, D(".075"))], 350
        )
        self.assertEqual(f["acceleration"], D(".01"))
        self.assertEqual(f["momentum"], D(".030"))
        self.assertEqual(f["remaining"], 250)
