import unittest
from unittest.mock import patch
from practice.market import contract, discover, winner
from practice.replay import replay
from tests.samples import gamma, depth, m


class MarketTests(unittest.TestCase):
    def test_mapping(self):
        self.assertEqual((m.up, m.down), ("11", "22"))
        for values in [
            dict(clobTokenIds=["11", "11"]),
            dict(closed=True),
            dict(acceptingOrders=False),
            dict(outcomes=["Yes", "No"]),
            dict(slug="eth-updown-5m-300"),
        ]:
            with self.assertRaises(ValueError):
                contract({**gamma(), **values}, "btc", 300)

    def test_stale_or_crossed(self):
        with self.assertRaises(ValueError):
            depth().verify(m, "UP", 360)
        with self.assertRaises(ValueError):
            depth("DOWN").verify(m, "UP", 350)

    def test_failure(self):
        with patch("practice.market.get", side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                discover("btc", 350)

    def test_determinism(self):
        frames = [
            (t, depth(price=p, size=4, now=t), depth("DOWN", 101 - p, now=t))
            for t, p in enumerate([40, 42, 45, 49, 50], 350)
        ]
        x = replay(m, frames)
        self.assertEqual(x, replay(m, frames))
        self.assertEqual(x[1][0], "FILLED")
        self.assertEqual(x[0][-1][1]["signal"], "UP")
        self.assertEqual(replay(m, frames[:3])[1][0], "ABSTAIN")
        self.assertEqual(replay(m, frames, settings={"price": ".45"})[1][0], "ABSTAIN")
        frames = [
            (t, depth(price=p, size=15, now=t), depth("DOWN", 101 - p, now=t))
            for t, p in enumerate([60, 58, 55, 51, 50], 350)
        ]
        self.assertEqual(replay(m, frames)[0][-1][1]["signal"], "DOWN")

    def test_no_price_resolution(self):
        for price in (0, 0.01, 0.96, 1):
            self.assertIsNone(
                winner(
                    m,
                    dict(
                        condition_id=m.cid,
                        market_slug=m.slug,
                        closed=False,
                        price=price,
                    ),
                    620,
                )
            )

    def test_independent_gate(self):
        from practice.strategy import check_intent
        from practice.risk import config
        from practice.ledger import Intent, UNIT
        from decimal import Decimal

        wrong = Intent(m, "DOWN", "22", UNIT, Decimal(".52"), 350, 1)
        with self.assertRaisesRegex(ValueError, "Direção"):
            check_intent(
                wrong,
                m,
                depth(),
                depth("DOWN", 51),
                [(t, Decimal(".4")) for t in range(340, 343)],
                350,
                config({}),
            )
