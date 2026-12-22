"""Deterministic Binance wire fixtures at a modern epoch, no external traffic."""

from io import BytesIO
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from practice import experts, feeds, market
from tests.test_phase5 import pair

BASE = 1_798_000_000
RAW = 12_345_678_901


def message(i, channel="aggTrade", asset="btc"):
    ms = (BASE + 5 * i) * 1000 + 123
    common = dict(p="92000.01", q="0.00025", T=ms, m=bool(i % 2), M=True)
    if channel == "trade":
        return dict(common, e=channel, E=ms + 2, s=asset.upper() + "USDT", t=RAW + i)
    agg = dict(common, a=RAW + i, f=RAW + 2 * i, l=RAW + 2 * i + 1)
    if channel == "HTTP":
        return agg
    return dict(agg, e=channel, E=ms + 2, s=asset.upper() + "USDT")


class EndPoll(Exception):
    pass


class Pipeline(unittest.TestCase):
    def setUp(self):
        self.h = feeds.Hub()
        self.h.assets = feeds.ASSETS
        self.h.connected = set(self.h.assets)
        self.h.series = {a: feeds.Series() for a in self.h.assets}
        self.mono = 100
        for t in (95, 96, 97):
            self.h.clock.add(BASE + 0.05, BASE, 0.1, t)
        self.timer = SimpleNamespace(
            monotonic=lambda: self.mono, time=lambda: BASE + self.mono - 100 + 0.3
        )
        p = patch.object(feeds, "time", self.timer)
        p.start()
        self.addCleanup(p.stop)

    def send(self, i, asset="btc", **changes):
        h = self.h
        self.mono = 100 + i * 5
        payload = message(i, h.channel, asset) | changes
        raw = json.dumps(dict(stream=asset + "usdt@" + h.channel, data=payload))
        h.dispatch(h.stop, h.assets, raw, self.timer.time(), self.mono)

    def drain(self):
        # Stop after draining the real bounded queue. No network or sleep.
        q = self.h.q
        get = q.get

        def take(timeout):
            if q.empty():
                raise EndPoll()
            return get(block=False)

        with patch.object(q, "get", side_effect=take), self.assertRaises(EndPoll):
            self.h.consume(self.h.stop, q)
        self.assertEqual(q.unfinished_tasks, 0)

    def snapshot(self, asset="btc"):
        return self.h.snapshot(asset, self.timer.time())

    def check_experts(self, v):
        self.assertTrue(v["usable"], v["quality"])
        x, _ = experts.features(
            *pair(), dict(spread=0.01, momentum=0, remaining=150), v
        )
        self.assertEqual(set(x), {"trend", "flow", "book"})
        self.assertGreater(x["flow"]["intensity"], 0)
        self.assertAlmostEqual(x["flow"]["pressure"], 0)

    def replay(self, channel):
        self.h.channel = channel
        for i in range(17):
            for asset in feeds.ASSETS:
                self.send(i, asset)
            self.drain()
        self.h.usd = dict(
            price=100, trade=self.timer.time(), received=self.timer.time()
        )
        self.assertEqual(self.snapshot()["quality"], "DIVERGENCE")
        self.assertNotIn("btc_usd", self.snapshot("eth"))
        self.h.usd = None
        for asset in feeds.ASSETS:
            v = self.snapshot(asset)
            self.assertEqual(v["stats"]["ws"], 17)
            self.assertEqual(v["bars"][-1][0], BASE + 65)
            self.assertEqual(v["bars"][-1][-1], 1 if channel == "trade" else 2)
            self.check_experts(v)

    def test_trade_all(self):
        self.replay("trade")

    def test_aggregate_all(self):
        self.replay("aggTrade")

    def test_field_rejections(self):
        for value in [
            None,
            True,
            -1,
            1798000000,
            1798000000000000,
            1.798e12,
            "1798000000000",
        ]:
            self.send(0, T=value)
        for bad in [
            dict(p="nan"),
            dict(q=False),
            dict(m="false"),
            dict(p="1e10"),
            dict(l=1),
            dict(a=True),
            dict(q="0"),
        ]:
            self.send(0, **bad)
        self.send(0, T=(BASE + 2) * 1000)
        self.send(0, T=(BASE - 12) * 1000)
        self.drain()
        v = self.snapshot()
        self.assertEqual(v["quality"], "REJECTED")
        self.assertEqual(
            v["rejections"],
            dict(timestamp=7, price=2, quantity=2, identity=3, future=1, expired=1),
        )
        self.assertIsNone(v["last"])

    def test_untrusted_clock_and_channel(self):
        self.h.clock = feeds.Clock()
        with self.assertRaises(ValueError):
            self.send(0, s="ETHUSDT")
        self.send(0)
        self.drain()
        self.assertEqual(
            self.snapshot()["rejections"], dict(channel_asset=1, unsynced=1)
        )
        self.assertFalse(self.snapshot()["usable"])

    def test_sparse_no_fabrication(self):
        for i in range(0, 17, 2):
            self.send(i, "hype", a=RAW + i // 2, f=RAW + i, l=RAW + i + 1)
            self.drain()
        v = self.snapshot("hype")
        self.assertFalse(v["usable"])
        self.assertLessEqual(len(v["bars"]), 1)
        self.assertGreater(v["closed_observed"], 0)
        self.assertNotIn("gaps", v["stats"])

    def test_discard_and_continuity(self):
        for i in range(17):
            self.send(i)
        self.drain()
        before = self.snapshot()["bars"]
        self.send(16)
        self.send(16, p="bad")
        self.drain()
        self.assertFalse(self.snapshot()["usable"])
        self.send(17)
        self.drain()
        self.assertEqual(self.snapshot()["bars"][:-1], before)
        self.send(18, T=None)
        self.send(19)
        self.drain()
        self.assertFalse(self.snapshot()["usable"])
        self.assertEqual(self.snapshot()["stats"]["gaps"], 1)

    def test_connected_rejections_http_recovery(self):
        h = self.h
        h.assets = ("btc",)

        def fetch(url):
            if url == feeds.BASE + "time":
                return {"serverTime": round(self.timer.time() * 1000)}
            if url == feeds.USD:
                raise HTTPError(url, 429, "private", None, None)
            self.assertIn("aggTrades?symbol=BTCUSDT", url)
            return [message(j, "HTTP") for j in range(max(i - 1, 0), i + 1)]

        for i in range(17):
            self.send(i, T=1)
            self.drain()
            if i == 0:
                self.assertEqual(self.snapshot()["state"], "RECEIVING_REJECTED")
            with (
                patch.object(feeds, "fetch", side_effect=fetch),
                patch.object(h.stop, "wait", side_effect=EndPoll),
                self.assertRaises(EndPoll),
            ):
                h.poll(h.stop, h.assets)
            self.drain()
        v = self.snapshot()
        self.assertEqual(v["source"], "Binance HTTP")
        self.assertEqual(v["stats"]["accepted"], 17)
        self.assertEqual(h.errors["coinbase_HTTP_429"], 17)
        self.check_experts(v)
        self.send(16)
        self.drain()
        self.assertEqual(self.snapshot()["source"], "Binance HTTP")
        self.send(17)
        self.drain()
        self.assertEqual(self.snapshot()["source"], "Binance WS")
        self.assertFalse(self.snapshot()["usable"])

    def test_old_connection_and_queue_latency(self):
        self.send(0)
        self.h.series["btc"].ws_version += 1
        self.send(1)
        self.mono += 9
        self.drain()
        v = self.snapshot()
        self.assertEqual(v["rejections"], {"old_connection": 1, "expired": 1})
        self.assertIsNone(v["last"])

    def test_stale_generation_in_flight(self):
        h = self.h

        def change(url):
            h.configure(())
            return {"serverTime": BASE * 1000}

        with patch.object(feeds, "fetch", side_effect=change):
            h.poll(h.stop, h.assets)
        self.assertFalse(h.clock.samples)
        self.assertFalse(h.series)
        self.assertFalse(h.errors)

    def test_generation(self):
        h = self.h
        stop = h.stop
        h.configure(())
        h.submit(stop, "btc", message(0), "Binance WS", BASE, 100)
        h.note_error(stop, "http", TimeoutError())
        self.assertEqual(h.report()["errors"], {})
        self.assertTrue(h.q.empty())

    def test_http_streams_closed(self):
        for url, fn, status in (
            (feeds.USD, feeds.fetch, 403),
            (market.GAMMA + "test", market.get, 404),
        ):
            fp = BytesIO(b"private")
            exc = HTTPError(url, status, "private", None, fp)
            with patch("urllib.request.build_opener") as build:
                build.return_value.open.side_effect = exc
                with self.assertRaises(HTTPError):
                    fn(url)
            self.assertTrue(fp.closed)
            self.assertEqual(feeds.failure(exc), "HTTP_" + str(status))
        self.assertEqual(
            feeds.failure(URLError("Tunnel connection failed: 403 private")),
            "proxy_tunnel_403",
        )
        self.assertEqual(
            feeds.failure(URLError(OSError("Tunnel connection failed: 403 private"))),
            "proxy_tunnel_403",
        )
