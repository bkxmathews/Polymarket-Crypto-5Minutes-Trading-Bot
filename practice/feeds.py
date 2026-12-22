"""Public spot telemetry. Exchange ticks are never Polymarket labels."""

from collections import Counter, deque
from datetime import datetime
import json
import math
import queue
import statistics
import threading
import time
from urllib import request
from .market import ASSETS, NoRedirect, require

BASE = "https://api.binance.com/api/v3/"
USD = "https://api.exchange.coinbase.com/products/BTC-USD/ticker"
STREAM = "wss://stream.binance.com:443/stream?streams="
AGE = 8


def fetch(url):
    require(url == USD or url.startswith(BASE), "Fonte inválida")
    with request.build_opener(NoRedirect).open(url, timeout=4) as response:
        return json.loads(response.read(200000))


def groups(assets, split):
    active = tuple(sorted(assets))
    if not split:
        return [active]
    return [
        part
        for part in (
            tuple(a for a in active if a in ("btc", "eth")),
            tuple(a for a in active if a not in ("btc", "eth")),
        )
        if part
    ]


def url_for(assets, channel):
    require(
        channel in ("aggTrade", "trade") and assets and set(assets) <= set(ASSETS),
        "Canal inválido",
    )
    return STREAM + "/".join(a + "usdt@" + channel for a in assets)


def percentiles(values):
    rows = sorted(values)
    return {
        f"p{p}": round(rows[math.ceil(p * len(rows) / 100) - 1], 2) if rows else None
        for p in (50, 95, 99)
    }


class Clock:
    def __init__(self):
        self.samples = deque(maxlen=9)

    def add(self, server, wall, elapsed, end):
        require(
            math.isfinite(server) and abs(server - wall) < 300 and 0 <= elapsed <= 3,
            "Relógio inválido",
        )
        self.samples.append((end, server - wall - elapsed / 2, elapsed / 2))

    def estimate(self, mono):
        rows = [
            (offset, err) for t, offset, err in self.samples if 0 <= mono - t <= 150
        ]
        if len(rows) < 3:
            return None
        offset = statistics.median(x for x, _ in rows)
        err = statistics.median(abs(x - offset) + e for x, e in rows)
        return dict(offset=offset, uncertainty=err, n=len(rows))


def positive(raw):
    n = float(raw)
    require(math.isfinite(n) and 0 < n < 1e10, "Valor de mercado inválido")
    return n


class Series:
    def __init__(self):
        self.bars = deque(maxlen=180)
        self.last = None
        self.stats = Counter()
        self.lags = deque(maxlen=512)
        self.waits = deque(maxlen=512)
        self.source = None
        self.first_bucket = None
        self.last_id = None
        self.last_raw = None

    def gap(self, reason):
        self.stats[reason] += 1
        self.bars.clear()
        self.first_bucket = None

    def accept(self, d, received, mono, processed, clock, source):
        channel = d["e"]
        require(channel in ("trade", "aggTrade"), "Canal inválido")
        stamp = positive(d["T"]) / 1000
        ident = d["a"] if channel == "aggTrade" else d["t"]
        first, last = (d["f"], d["l"]) if channel == "aggTrade" else (ident, ident)
        require(
            type(d["m"]) is bool
            and all(type(i) is int and i >= 0 for i in (ident, first, last))
            and last >= first,
            "Identidade inválida",
        )
        price, qty = positive(d["p"]), positive(d["q"])
        if self.source != source:
            if self.source:
                self.gap("source_change")
            self.last_id = self.last_raw = self.last = None
            self.source = source
        if self.last_id is not None:
            if ident <= self.last_id:
                self.stats[
                    "duplicate" if ident == self.last_id else "out_of_order"
                ] += 1
                return
            if stamp < self.last["trade"] or first <= self.last_raw:
                self.stats["out_of_order"] += 1
                return
        if not clock or clock["uncertainty"] > 1:
            self.stats["unsynced"] += 1
            self.bars.clear()
            self.first_bucket = None
            return
        lag = received + clock["offset"] - stamp
        wait = processed - mono
        if (
            lag < -clock["uncertainty"]
            or wait < 0
            or lag + wait + clock["uncertainty"] > AGE
        ):
            self.stats["expired"] += 1
            return
        if self.last_id is not None and (
            ident != self.last_id + 1 or first != self.last_raw + 1
        ):
            self.gap("gaps")
        self.last_id = ident
        self.last_raw = last
        self.lags.append(1000 * lag)
        self.waits.append(1000 * wait)
        self.stats["accepted"] += 1
        self.stats["ws" if source == "Binance WS" else "http"] += 1
        self.last = dict(
            trade=stamp,
            received=received,
            processed=received + wait,
            mono=processed,
            price=price,
            id=ident,
        )
        bucket = int(stamp // 5) * 5
        if self.first_bucket is None:
            self.first_bucket = bucket
        if not self.bars or bucket != self.bars[-1][0]:
            self.bars.append([bucket, price, price, price, price, 0.0, 0.0, 0])
        row = self.bars[-1]
        row[2] = max(row[2], price)
        row[3] = min(row[3], price)
        row[4] = price
        row[5 + int(d["m"])] += price * qty
        row[7] += last - first + 1

    def view(self, wall, mono, clock, connected, usd):
        state = "CONNECTED_IDLE" if connected else "OFFLINE"
        out = dict(
            state=state,
            connected=connected,
            source=self.source,
            clock=clock,
            stats=dict(self.stats),
            last=self.last,
            latency_ms=percentiles(self.lags),
            queue_ms=percentiles(self.waits),
            bars=[],
            usable=False,
        )
        if (
            self.last
            and mono - self.last["mono"] <= AGE
            and connected
            and self.source == "Binance WS"
        ):
            out["state"] = "CONNECTED"
        if not clock or clock["uncertainty"] > 1:
            out["quality"] = "CLOCK_UNKNOWN"
            return out
        if not self.last:
            out["quality"] = "NO_TRADES"
            return out
        now = wall + clock["offset"]
        age = now - self.last["trade"]
        out["age"] = age
        if (
            mono < self.last["mono"]
            or self.last["processed"] > wall
            or age < -clock["uncertainty"]
            or age + clock["uncertainty"] > AGE
        ):
            out["state"] = "CONNECTED_IDLE" if connected else "OFFLINE"
            out["quality"] = "STALE"
            return out
        if self.source == "Binance WS" and not connected:
            out["quality"] = "DISCONNECTED"
            return out
        out["state"] = "LIVE" if self.source == "Binance WS" else "HTTP"
        if (
            usd
            and 0 <= wall - usd["received"] < AGE
            and -1 <= wall - usd["trade"] < AGE
        ):
            out["btc_usd"] = usd
            out["basis_usdt_usd"] = self.last["price"] / usd["price"] - 1
            if abs(out["basis_usdt_usd"]) > 0.02:
                out["quality"] = "DIVERGENCE"
                return out
        # Only closed, consecutive, observed buckets. No forward filling.
        end = int((now - clock["uncertainty"] - AGE) // 5) * 5
        closed = {
            r[0]: list(r) for r in self.bars if r[0] < end and r[0] != self.first_bucket
        }
        rows = []
        for t in range(end - 5, end - 305, -5):
            if t not in closed:
                break
            rows.append(closed[t])
        out["bars"] = rows[::-1]
        out["usable"] = len(rows) >= 12
        out["quality"] = "OK" if out["usable"] else "INCOMPLETE"
        return out


class Hub:
    """One bounded feed generation per active asset set, independent of contract IDs."""

    def __init__(self, connect=None, channel="aggTrade", split=False, capacity=1024):
        self.connect = connect
        self.channel = channel
        self.split = split
        self.capacity = capacity
        self.assets = ()
        self.stop = threading.Event()
        self.lock = threading.RLock()
        self.clock = Clock()
        self.series = {}
        self.connected = set()
        self.errors = Counter()
        self.high_water = 0
        self.usd = None
        self.q = queue.Queue(capacity)
        self.threads = []
        self.contract = {}
        self.latest = {}

    def configure(self, assets):
        assets = tuple(sorted(assets))
        if self.assets == assets:
            return
        require(set(assets) <= set(ASSETS), "Ativo inválido")
        self.stop.set()
        with self.lock:
            self.assets = assets
            stop = self.stop = threading.Event()
            self.series = {a: Series() for a in assets}
            self.connected = set()
            self.clock = Clock()
            self.q = queue.Queue(self.capacity)
            self.high_water = 0
            self.usd = None
            self.threads = []
            if not assets:
                return
            jobs = [(self.consume, (stop, self.q)), (self.poll, (stop, assets))]
            if self.connect:
                jobs.extend(
                    (self.listen, (stop, g)) for g in groups(assets, self.split)
                )
            for fn, args in jobs:
                t = threading.Thread(target=fn, args=args, daemon=True)
                t.start()
                self.threads.append(t)

    def submit(self, stop, asset, d, source, wall, mono):
        with self.lock:
            if stop.is_set():
                return
            try:
                self.q.put_nowait((asset, d, source, wall, mono))
                self.high_water = max(self.high_water, self.q.qsize())
            except queue.Full:
                self.series[asset].gap("dropped")

    def consume(self, stop, q):
        while not stop.is_set():
            try:
                a, d, source, wall, mono = q.get(timeout=0.5)
            except queue.Empty:
                continue
            with self.lock:
                if stop.is_set():
                    return
                try:
                    self.series[a].accept(
                        d,
                        wall,
                        mono,
                        time.monotonic(),
                        self.clock.estimate(mono),
                        source,
                    )
                except (ValueError, TypeError, KeyError, OverflowError):
                    self.series[a].gap("invalid")

    def dispatch(self, stop, assets, raw, wall, mono):
        frame = json.loads(raw)
        d = frame["data"]
        pair = d["s"]
        asset = pair[:-4].lower()
        require(
            asset in assets
            and pair == asset.upper() + "USDT"
            and d["e"] == self.channel
            and frame["stream"] == pair.lower() + "@" + self.channel,
            "Canal divergente",
        )
        self.submit(stop, asset, d, "Binance WS", wall, mono)

    def listen(self, stop, assets):
        delay = 1
        while not stop.is_set():
            try:
                with self.connect(
                    url_for(assets, self.channel),
                    open_timeout=5,
                    close_timeout=1,
                    ping_interval=15,
                    ping_timeout=10,
                    max_queue=32,
                    max_size=65536,
                ) as ws:
                    with self.lock:
                        if stop.is_set():
                            return
                        self.connected.update(assets)
                    while not stop.is_set():
                        try:
                            raw = ws.recv(timeout=1)
                        except TimeoutError:
                            continue
                        self.dispatch(stop, assets, raw, time.time(), time.monotonic())
                        delay = 1
            except Exception as exc:
                with self.lock:
                    self.errors["WS_" + type(exc).__name__] += 1
            finally:
                with self.lock:
                    if not stop.is_set():
                        self.connected.difference_update(assets)
                        for a in assets:
                            self.series[a].gap("disconnects")
            stop.wait(delay)
            delay = min(60, delay * 2)

    def poll(self, stop, assets):
        due = usd_due = 0
        next_http = {a: 0 for a in assets}
        anchor = time.time() - time.monotonic()
        while not stop.is_set():
            mono = time.monotonic()
            if abs(time.time() - mono - anchor) > 1:
                with self.lock:
                    if stop.is_set():
                        return
                    self.clock = Clock()
                    self.usd = None
                    for a in assets:
                        self.series[a].gap("clock_jump")
                anchor = time.time() - mono
                due = 0
            if mono >= due:
                try:
                    wall = time.time()
                    stamp = fetch(BASE + "time")["serverTime"] / 1000
                    end = time.monotonic()
                    with self.lock:
                        if stop.is_set():
                            return
                        self.clock.add(stamp, wall, end - mono, end)
                except Exception as exc:
                    self.errors["clock_" + type(exc).__name__] += 1
                due = mono + (30 if self.clock.estimate(time.monotonic()) else 3)
            if stop.is_set():
                return
            if "btc" in assets and mono >= usd_due:
                usd_due = mono + 6
                try:
                    t = fetch(USD)
                    with self.lock:
                        if stop.is_set():
                            return
                        self.usd = dict(
                            price=positive(t["price"]),
                            trade=datetime.fromisoformat(
                                t["time"].replace("Z", "+00:00")
                            ).timestamp(),
                            received=time.time(),
                        )
                except Exception as exc:
                    self.errors["coinbase_" + type(exc).__name__] += 1
            for a in assets:
                if stop.is_set():
                    return
                if a in self.connected or mono < next_http[a]:
                    continue
                next_http[a] = mono + 5
                try:
                    rows = fetch(
                        BASE + "aggTrades?symbol=" + a.upper() + "USDT&limit=100"
                    )
                    wall, received = time.time(), time.monotonic()
                    for d in rows:
                        if a in self.connected:
                            break
                        self.submit(
                            stop,
                            a,
                            dict(d, e="aggTrade"),
                            "Binance HTTP",
                            wall,
                            received,
                        )
                except Exception as exc:
                    self.errors["http_" + type(exc).__name__] += 1
            stop.wait(0.5)

    def snapshot(self, a, wall):
        with self.lock:
            mono = time.monotonic()
            if a not in self.series:
                return dict(usable=False, state="STOP", quality="INACTIVE", bars=[])
            return self.series[a].view(
                wall,
                mono,
                self.clock.estimate(mono),
                a in self.connected,
                self.usd if a == "btc" else None,
            )

    def report(self):
        with self.lock:
            return dict(
                channel=self.channel,
                split=self.split,
                queue=self.q.qsize(),
                capacity=self.capacity,
                queue_peak=self.high_water,
                websocket=bool(self.connect),
                errors=dict(self.errors),
                feeds={a: self.snapshot(a, time.time()) for a in self.assets},
                contracts={a: list(v) for a, v in self.contract.items()},
                latest=dict(self.latest),
            )
