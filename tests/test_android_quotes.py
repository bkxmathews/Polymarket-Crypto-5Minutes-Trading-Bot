import json
import tempfile
import unittest
from pathlib import Path
from decimal import Decimal as D
from dataclasses import replace
from unittest.mock import patch

from practice.engine import Engine, reference, confirm_pair
from practice.market import book
from practice.risk import command, config, account
from practice.strategy import analyze
from practice.ledger import Intent, Ledger, UNIT
from practice.web import snapshot
from tests.samples import m, depth, gamma


class QuoteTests(unittest.TestCase):
    def test_sort_and_invalid_books(self):
        raw = dict(
            market=m.cid,
            asset_id=m.up,
            tick_size=".01",
            timestamp=350000,
            min_order_size="5",
            bids=[dict(price=p, size=10) for p in [".01", ".49"]],
            asks=[dict(price=p, size=10) for p in [".99", ".50"]],
        )
        b = book(m, "UP", raw, 350)
        self.assertEqual((b.mid, b.minimum), (D(".495"), D(5)))
        for changes, error in [
            ({"asks": []}, "lado vazio"),
            ({"bids": []}, "lado vazio"),
            ({"bids": [dict(price=".55", size=2)]}, "cruzado"),
            ({"timestamp": 341999}, "idade"),
            ({"timestamp": 352000}, "idade"),
            ({"min_order_size": -1}, "Número inválido"),
        ]:
            with self.assertRaisesRegex(ValueError, error):
                book(m, "UP", raw | changes, 350)

    def test_temporal_alignment(self):
        raw = gamma() | dict(outcomePrices=[".10", ".90"])
        for stamp in [None, "1970-01-01T00:05:49Z"]:
            with self.assertRaisesRegex(ValueError, "Divergência"):
                reference(raw | dict(updatedAt=stamp), depth(), 350, {})
        self.assertTrue(
            reference(raw | dict(updatedAt="1970-01-01T00:02:00Z"), depth(), 350, {})
        )
        up, dn = depth(), depth("DOWN", 51)
        with patch("time.time", return_value=351):
            for shift in [0, 2, 1]:

                def fresh(market, side):
                    return depth(
                        side,
                        50 + shift if side == "UP" else 51 - shift,
                        now=351 if shift else 350,
                    )

                with patch("practice.engine.book", fresh):
                    d = {}
                    if shift != 1:
                        with self.assertRaises(ValueError):
                            confirm_pair(m, up, dn, config({}), d)
                    else:
                        confirm_pair(m, up, dn, config({}), d)
                        self.assertTrue(d["confirmed"])

    def test_minimum_never_raises_stake(self):
        hot = [(t, D(".4")) for t in range(345, 350)]
        up = replace(depth(size=6), minimum=D(5))
        signal, info = analyze(m, up, depth("DOWN", 51), hot, 350, config({}), 1)
        self.assertIsNone(signal)
        self.assertLess(info["planned"], 5)
        self.assertIn("mínimo", info["reason"])

    def test_reject_down_and_upgrade(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "demo"
            store = Ledger(path)
            Engine(store)
            command(store, "RUN")
            intent = Intent(m, "DOWN", "22", UNIT, D(".18"), 350, 1)
            o = store.reserve(
                intent,
                350,
                evidence=dict(first_ask=".16", down=".16", slip_limit=".02"),
            )
            store.ack(o)
            self.assertEqual(
                store.match(o, depth("DOWN", 19, now=351), 351), "REJECTED"
            )
            state = snapshot(store)
            self.assertEqual(state["account"]["cash"], 100 * UNIT)
            diag = state["orders"][0]["diagnostic"]
            self.assertIn("0.19 > limite 0.18", diag["reason"])
            self.assertEqual(diag["quantity_available"], 0)
            self.assertEqual(state["orders"][0]["qty"], 0)
            with store.tx() as db:
                db.execute(
                    "drop table diagnostics"
                )  # emulate pre-update schema in test sandbox
                db.execute(
                    "update control set config=?", (json.dumps(dict(interval=8)),)
                )
            new = Ledger(path)
            new.recover()
            state = snapshot(new)
            self.assertEqual(state["config"]["interval"], 8)
            self.assertEqual(state["orders"][0]["id"], o)
            self.assertEqual(state["orders"][0]["diagnostic"]["first_ask"], ".16")
            self.assertIn("Registro antigo", state["orders"][0]["diagnostic"]["reason"])
            self.assertEqual(state["account"]["cash"], 100 * UNIT)

    def test_history_gap_and_expiration(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = Ledger(Path(tmp) / "db")
            engine = Engine(s)
            command(s, "PAUSE")

            def scan(t, fail=False):
                def reader(market, side):
                    if fail:
                        raise TimeoutError()
                    return depth(side, 50 if side == "UP" else 51, now=t)

                with (
                    patch("time.time", return_value=t),
                    patch(
                        "practice.engine.get",
                        return_value=gamma() | dict(outcomePrices=[".5", ".5"]),
                    ),
                    patch("practice.engine.book", reader),
                ):
                    engine.scan("btc", "PAUSE", config({}), 1)
                    return snapshot(s)["markets"]["btc"]

            scan(350)
            scan(355, True)
            self.assertEqual(scan(360)["history"], 1)
            self.assertIn("repetido", scan(360)["reason"])
            self.assertEqual(scan(385)["history"], 0)
            with patch("time.time", return_value=394):
                q = snapshot(s)["markets"]["btc"]
                self.assertIn("expirada", q["status"])
                self.assertIn("histórico", q["reason"])
