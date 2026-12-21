import tempfile, unittest, sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from practice.ledger import *
from practice.risk import command, account
from tests.samples import m, depth


class LedgerTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.s = Ledger(d.name + "/db")
        self.s.recover()
        command(self.s, "RUN")
        self.i = Intent(m, "UP", "11", UNIT, D(".51"), 350, 1)

    def order(self):
        oid = self.s.reserve(self.i, 350)
        self.assertTrue(self.s.ack(oid))
        return oid

    def balance(self):
        with self.s.tx(False) as db:
            return account(db, 601)

    def test_identity_and_budget(self):
        for bad in [
            dict(token="22"),
            dict(budget=-1),
            dict(budget=2 * UNIT),
            dict(cap=D("NaN")),
        ]:
            with self.assertRaises(ValueError):
                self.s.reserve(replace(self.i, **bad), 350)
        with self.assertRaises(AttributeError):
            self.i.budget = 22

    def test_duplicate_partial(self):
        o = self.order()
        self.assertEqual(self.s.match(o, depth(size=1), 350), "PARTIAL")
        self.s.match(o, depth(), 350)
        self.s.cancel(o)
        self.assertEqual(self.balance()["exposure"], 512500)
        with self.assertRaises(sqlite3.IntegrityError):
            self.order()

    def test_timeout(self):
        o = self.order()
        self.assertEqual(self.s.match(o, depth(), 350, True), "UNKNOWN")
        self.assertEqual(self.balance()["exposure"], UNIT)
        self.s = Ledger(self.s.path)
        self.s.recover()
        self.s.recover()
        with self.s.tx(False) as db:
            self.assertEqual(row(db, o)["state"], "FILLED")
            self.assertEqual(db.execute("select count(*) from fills").fetchone()[0], 1)

    def test_out_of_order(self):
        o = self.s.reserve(self.i, 350)
        self.assertEqual(self.s.match(o, depth(), 350), "RESERVED")
        self.s.cancel(o)
        self.assertFalse(self.s.ack(o))
        self.assertEqual(self.balance()["slots"], 0)

    def test_reject(self):
        o = self.order()
        self.assertEqual(self.s.match(o, depth(price=55), 350), "REJECTED")
        self.assertEqual(self.balance()["exposure"], 0)

    def test_expiry(self):
        self.assertEqual(self.s.match(self.order(), depth(), 358), "EXPIRED")

    def test_kill(self):
        o = self.order()
        command(self.s, "KILL")
        self.s.recover()
        with self.assertRaises(ValueError):
            command(self.s, "RUN")
        self.assertEqual(self.s.match(o, depth(), 350), "CANCELLED")

    def test_race(self):
        command(self.s, "PAUSE")
        command(self.s, "SAVE", dict(assets=["btc", "eth"], per_asset="1", total="1"))
        command(self.s, "RUN")

        def send(a):
            try:
                self.s.reserve(
                    replace(self.i, epoch=4, market=replace(m, cid=a, asset=a)), 350
                )
                return True
            except ValueError:
                return False

        with ThreadPoolExecutor(2) as p:
            self.assertEqual(sum(p.map(send, ["btc", "eth"])), 1)
        self.assertEqual(self.balance()["exposure"], UNIT)

    def test_official_only(self):
        from practice.settlement import settle, stats

        o = self.order()
        self.s.match(o, depth(size=1), 350)
        r = dict(
            market_slug=m.slug,
            condition_id=m.cid,
            closed=False,
            outcomePrices=[1, 0],
            tokens=[
                dict(outcome="Down", token_id="22", winner=True),
                dict(outcome="Up", token_id="11", winner=False),
            ],
        )
        fetch = lambda url: r
        self.assertFalse(settle(self.s, o, 605, fetch))
        r["closed"] = True
        self.assertTrue(settle(self.s, o, 605, fetch))
        self.assertFalse(settle(self.s, o, 605, fetch))
        self.s.recover()
        self.assertEqual(self.balance()["loss"], 512500)
        with self.s.tx(False) as db:
            self.assertEqual(stats(db)[0]["wins"], 0)
        command(self.s, "SAVE", dict(daily="1"))
        command(self.s, "RUN")
        with self.assertRaisesRegex(ValueError, "diário"):
            self.s.reserve(
                replace(
                    self.i,
                    market=replace(m, start=600, cid="next"),
                    created=610,
                    epoch=4,
                ),
                610,
            )

    def test_corrupt_cost_stops_recovery(self):
        oid = self.order()
        self.s.match(oid, depth(), 350)
        with self.s.tx() as db:
            db.execute("update fills set cost=2000000")
        with self.assertRaisesRegex(ValueError, "inconsistente"):
            self.s.recover()

    def test_mixed_levels_price_cap(self):
        o = self.order()
        b = replace(
            depth(), asks=((D(".50"), D(".5")), (D(".51"), D(".5")), (D(".52"), D(100)))
        )
        self.assertEqual(self.s.match(o, b, 350), "PARTIAL")
        with self.s.tx(False) as db:
            self.assertEqual(db.execute("select count(*) from fills").fetchone()[0], 2)
        self.assertEqual(self.balance()["exposure"], 517498)

    def test_per_asset_and_max_slots(self):
        for k, reason in [
            ("per_asset", "ativo"),
            ("slots", "vagas"),
            ("drawdown", "Drawdown"),
        ]:
            with self.subTest(k=k):
                store = Ledger(str(self.s.path) + k)
                command(store, "SAVE", {k: 1})
                command(store, "RUN")
                store.reserve(replace(self.i, epoch=2), 350)
                with self.assertRaisesRegex(ValueError, reason):
                    store.reserve(
                        replace(
                            self.i,
                            epoch=2,
                            market=replace(m, cid="other", start=600),
                            created=605,
                        ),
                        605,
                    )

    def test_cancel_uncommitted_after_restart(self):
        o = self.order()
        Ledger(self.s.path).recover()
        self.assertEqual(self.s.match(o, depth(), 350), "CANCELLED")
        self.assertEqual(self.balance()["cash"], 100 * UNIT)
