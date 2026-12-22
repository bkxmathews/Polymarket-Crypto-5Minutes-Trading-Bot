"""Public spot telemetry. Exchange ticks are never Polymarket labels."""

from collections import Counter, deque
from datetime import datetime
import json
import math
import queue
import re
import statistics
import threading
import time
from urllib import request
from urllib.error import HTTPError, URLError
from .market import ASSETS, open_public, require

BASE = "https://api.binance.com/api/v3/"
USD = "https://api.exchange.coinbase.com/products/BTC-USD/ticker"
STREAM = "wss://stream.binance.com:443/stream?streams="
AGE = 8


def fetch(url):
    require(url == USD or url.startswith(BASE), "Fonte inválida")
    req = request.Request(
        url,
        headers={
            "User-Agent": "PolyPractice/6.2",
            "Accept": "application/json",
            "Cache-Control": "no-cache",
        },
    )
    with open_public(req) as response:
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
        self.rtt = deque(maxlen=32)

    def add(self, server, wall, elapsed, end):
        self.rtt.append(round(1000 * elapsed, 2))
        require(0 <= elapsed <= 3, "clock_rtt")
        require(
            math.isfinite(server) and abs(server - wall) < 300,
            "clock_offset",
        )
        self.samples.append((end, server - wall - elapsed / 2, elapsed / 2))

    def diagnostics(self, mono):
        offsets = [x for t, x, _ in self.samples if 0 <= mono - t <= 150]
        return dict(
            rtt_ms=percentiles(self.rtt),
            estimate=self.estimate(mono),
            valid=len(offsets),
            last_good_s=mono - self.samples[-1][0] if self.samples else None,
            offset_std_ms=round(statistics.pstdev(offsets) * 1000, 2)
            if len(offsets) > 1
            else None,
        )

    def estimate(self, mono):
        rows = [
            (offset, err) for t, offset, err in self.samples if 0 <= mono - t <= 150
        ]
        if len(rows) < 3:
            return None
        offset = statistics.median(x for x, _ in rows)
        err = statistics.median(abs(x - offset) + e for x, e in rows)
        return dict(offset=offset, uncertainty=err, n=len(rows))


def milliseconds(raw):
    # Binance JSON in default timeUnit. Reject seconds, microseconds and coercions.
    require(type(raw) is int and 10**12 <= raw < 10**13, "timestamp")
    return raw / 1000


def failure(exc):
    from .transport import TransportError

    if isinstance(exc, TransportError):
        return str(exc)
    if getattr(getattr(exc, "sent", None), "reason", None) == "keepalive ping timeout":
        return "keepalive_timeout"
    if type(exc) is ValueError and str(exc) in (
        "clock_rtt",
        "clock_offset",
        "timestamp",
    ):
        return str(exc).removeprefix("clock_")
    if isinstance(exc, HTTPError):
        return "HTTP_" + str(exc.code)
    if isinstance(exc, URLError):
        cause = exc.reason
        tunnel = re.search(r"Tunnel connection failed: ([1-5][0-9]{2})\b", str(cause))
        if tunnel:
            return "proxy_tunnel_" + tunnel[1]
        return "URLError_" + type(cause).__name__
    code = getattr(getattr(exc, "response", None), "status_code", None)
    if type(code) is int and 100 <= code <= 599:
        return type(exc).__name__ + "_" + str(code)
    return type(exc).__name__


def positive(raw):
    require(type(raw) in (str, int, float), "number")
    n = float(raw)
    require(math.isfinite(n) and 0 < n < 1e10, "Valor de mercado inválido")
    return n


def amount(value, reason):
    try:
        return positive(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(reason) from None


class Series:
    def __init__(self):
        self.bars = deque(maxlen=180)
        self.last = None
        self.stats = Counter()
        self.rejected = Counter()
        self.pending_check = False
        self.ws_seen = None
        self.ws_valid = None
        self.ws_expiry = None
        self.ws_since = None
        self.ws_version = 0
        self.transport = None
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

    def reject(self, reason, *, uncertain=False):
        self.rejected[reason] += 1
        self.stats[reason] += 1
        if uncertain:
            self.stats["invalid"] += 1
            self.pending_check = True

    def needs_http(self, mono, connected):
        if not connected or self.source == "Binance HTTP":
            return True
        if self.ws_valid is None and self.ws_seen is not None:
            return True
        start = self.ws_valid if self.ws_valid is not None else self.ws_since
        if self.ws_valid is not None:
            return mono >= self.ws_expiry
        return start is not None and mono - start >= AGE

    def accept(self, d, received, mono, processed, clock, source):
        self.stats["received"] += 1
        ws = source == "Binance WS"
        self.stats["ws_received" if ws else "http_received"] += 1
        if ws:
            self.ws_seen = mono
        try:
            require(
                isinstance(d, dict) and d.get("e") in ("trade", "aggTrade"), "channel"
            )
            channel = d["e"]
            stamp = milliseconds(d.get("T"))
            if ws and "E" in d:
                milliseconds(d["E"])
            ident = d.get("a" if channel == "aggTrade" else "t")
            first, last = (
                (d.get("f"), d.get("l")) if channel == "aggTrade" else (ident, ident)
            )
            require(
                type(d.get("m")) is bool
                and all(type(i) is int and 0 <= i < 2**63 for i in (ident, first, last))
                and last >= first,
                "identity",
            )
            price = amount(d.get("p"), "price")
            qty = amount(d.get("q"), "quantity")
        except ValueError as exc:
            self.reject(
                str(exc), uncertain=self.source is None or source == self.source
            )
            raise
        # f/l and t refer to raw trades. Never compare aggregate IDs to trade IDs.
        transport = (source, channel)
        same = self.transport == transport
        if self.last is not None:
            if same and ident <= self.last_id:
                self.reject("duplicate" if ident == self.last_id else "out_of_order")
                return
            if stamp < self.last["trade"] or first <= self.last_raw:
                self.reject("out_of_order" if same else "source_overlap")
                return
        if not clock or clock["uncertainty"] > 1:
            self.reject("unsynced")
            return
        lag = received + clock["offset"] - stamp
        wait = processed - mono
        if lag < -clock["uncertainty"]:
            self.reject("future")
            return
        if wait < 0 or lag + wait + clock["uncertainty"] > AGE:
            self.reject("expired")
            return
        if self.last is not None:
            if not same:
                self.gap("source_change" if source != self.source else "channel_change")
                self.lags.clear()
                self.waits.clear()
            elif ident != self.last_id + 1 or first != self.last_raw + 1:
                self.gap("gaps")
        self.transport = transport
        self.source = source
        self.pending_check = False
        if ws:
            self.ws_valid = mono
            self.ws_expiry = mono + AGE - lag - clock["uncertainty"]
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
            self.stats["candles_started"] += 1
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
            rejections=dict(self.rejected),
            ws_last_seen_s=None if self.ws_seen is None else mono - self.ws_seen,
            ws_last_valid_s=None if self.ws_valid is None else mono - self.ws_valid,
            observed_bars=len(self.bars),
            closed_observed=0,
            required=12,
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
        ws_recent = connected and self.ws_seen is not None and mono - self.ws_seen < AGE
        if self.pending_check or (
            self.last is None and self.rejected and (ws_recent or not connected)
        ):
            out.update(
                state="RECEIVING_REJECTED" if ws_recent else "REJECTED",
                quality="REJECTED",
            )
            if not clock or clock["uncertainty"] > 1:
                out["quality"] = "CLOCK_UNKNOWN"
            return out
        if not clock or clock["uncertainty"] > 1:
            out["quality"] = "CLOCK_UNKNOWN"
            return out
        if not self.last:
            out["quality"] = "NO_TRADES" if connected else "OFFLINE"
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
            if ws_recent and self.ws_seen != self.ws_valid:
                out["state"] = "RECEIVING_REJECTED"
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
        out["closed_observed"] = len(closed)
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
        self.availability = {}
        self.router = None
        self.profile_error = None
        self.progress_lock = threading.Lock()
        self.progress_cache = None

    def configure(self, assets):
        assets = tuple(sorted(assets))
        require(set(assets) <= set(ASSETS), "Ativo inválido")
        with self.lock:
            if self.assets == assets:
                return
            self.stop.set()
            self.errors.clear()
            self.assets = assets
            stop = self.stop = threading.Event()
            self.series = {a: Series() for a in assets}
            self.availability = {a: deque(maxlen=300) for a in assets}
            self.connected = set()
            self.clock = Clock()
            self.q = queue.Queue(self.capacity)
            self.high_water = 0
            self.usd = None
            self.threads = []
            if not assets:
                return
            jobs = [
                (self.consume, (stop, self.q)),
                (self.synchronize, (stop,)),
                (self.monitor, (stop,)),
                (self.poll, (stop, assets)),
            ]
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
            if stop is not self.stop or stop.is_set():
                return
            try:
                self.q.put_nowait(
                    (asset, d, source, wall, mono, self.series[asset].ws_version)
                )
                self.high_water = max(self.high_water, self.q.qsize())
            except queue.Full:
                self.series[asset].rejected["dropped"] += 1
                self.series[asset].gap("dropped")

    def consume(self, stop, q):
        while not stop.is_set():
            try:
                a, d, source, wall, mono, version = q.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                with self.lock:
                    if stop.is_set():
                        return
                    current = self.series[a]
                    if version != current.ws_version and source == "Binance WS":
                        current.reject("old_connection")
                        continue
                    if source == "Binance HTTP" and not current.needs_http(
                        mono, a in self.connected
                    ):
                        current.stats["superseded_http"] += 1
                        continue
                    try:
                        current.accept(
                            d,
                            wall,
                            mono,
                            time.monotonic(),
                            self.clock.estimate(mono),
                            source,
                        )
                    except ValueError:
                        # Series has already recorded a bounded, field-specific reason.
                        continue
            finally:
                q.task_done()

    def dispatch(self, stop, assets, raw, wall, mono):
        asset = None
        reason = "frame"
        try:
            frame = json.loads(raw)
            stream = frame["stream"]
            d = frame["data"]
            asset = stream.split("@")[0].removesuffix("usdt")
            reason = "channel_asset"
            require(
                asset in assets
                and stream == asset + "usdt@" + self.channel
                and d["s"] == asset.upper() + "USDT"
                and d["e"] == self.channel,
                "Canal divergente",
            )
        except (KeyError, TypeError, ValueError, AttributeError):
            with self.lock:
                if not stop.is_set():
                    self.errors[reason] += 1
                    if asset in assets:
                        series = self.series[asset]
                        series.stats["received"] += 1
                        series.stats["ws_received"] += 1
                        series.ws_seen = mono
                        series.reject(reason)
            raise ValueError(reason) from None
        self.submit(stop, asset, d, "Binance WS", wall, mono)

    def note_error(self, stop, provider, exc):
        if isinstance(exc, HTTPError):
            exc.close()
        with self.lock:
            if stop is self.stop:
                self.errors[provider + "_" + failure(exc)] += 1

    def listen(self, stop, assets):
        delay = 1
        while not stop.is_set():
            connected_at = time.monotonic()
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
                        for a in assets:
                            self.series[a].ws_since = time.monotonic()
                    while not stop.is_set():
                        try:
                            raw = ws.recv(timeout=1)
                        except TimeoutError:
                            continue
                        try:
                            self.dispatch(
                                stop,
                                assets,
                                raw,
                                *getattr(
                                    ws, "received", (time.time(), time.monotonic())
                                ),
                            )
                        except ValueError:
                            continue
                        if time.monotonic() - connected_at >= 30:
                            delay = 1
            except Exception as exc:
                self.note_error(stop, "WS", exc)
            finally:
                with self.lock:
                    if not stop.is_set():
                        self.connected.difference_update(assets)
                        for a in assets:
                            series = self.series[a]
                            series.ws_version += 1
                            series.ws_seen = series.ws_valid = None
                            if series.source == "Binance HTTP":
                                series.stats["disconnects"] += 1
                            else:
                                series.gap("disconnects")
            stop.wait(delay)
            delay = min(60, delay * 2)

    def synchronize(self, stop):
        due = 0
        failures = 0
        anchor = time.time() - time.monotonic()
        while not stop.is_set():
            mono = time.monotonic()
            if abs(time.time() - mono - anchor) > 1:
                with self.lock:
                    if stop.is_set():
                        return
                    self.clock = Clock()
                    self.usd = None
                    for a in self.assets:
                        self.series[a].gap("clock_jump")
                failures = 0
                anchor = time.time() - mono
                due = 0
            if mono >= due:
                try:
                    wall = time.time()
                    started = time.monotonic()
                    stamp = milliseconds(fetch(BASE + "time")["serverTime"])
                    end = time.monotonic()
                    with self.lock:
                        if stop.is_set():
                            return
                        self.clock.add(stamp, wall, end - started, end)
                        failures = 0
                except Exception as exc:
                    failures = min(4, failures + 1)
                    self.note_error(stop, "clock", exc)
                with self.lock:
                    if stop.is_set():
                        return
                    estimate = self.clock.estimate(time.monotonic())
                    ready = estimate and estimate["uncertainty"] <= 1
                    due = time.monotonic() + (
                        min(20, 2**failures) if failures else 20 if ready else 3
                    )
            if stop.is_set():
                return
            stop.wait(0.5)

    def poll(self, stop, assets):
        usd_due = 0
        next_http = {a: 0 for a in assets}
        idle = Counter()
        stale_page = set()
        while not stop.is_set():
            mono = time.monotonic()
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
                    self.note_error(stop, "coinbase", exc)
            for a in assets:
                if stop.is_set():
                    return
                with self.lock:
                    if stop.is_set():
                        return
                    mono = time.monotonic()
                    if (
                        mono < next_http[a]
                        or not self.clock.estimate(mono)
                        or not self.series[a].needs_http(mono, a in self.connected)
                    ):
                        continue
                    series = self.series[a]
                    # fromId is inclusive and refers to aggregate IDs only.
                    cursor = (
                        series.last_id + 1
                        if (
                            series.transport
                            and series.transport[1] == "aggTrade"
                            and a not in stale_page
                            and series.last
                            and 0 <= mono - series.last["mono"] < 60
                        )
                        else None
                    )
                next_http[a] = time.monotonic() + 5
                try:
                    rows = fetch(
                        BASE
                        + "aggTrades?symbol="
                        + a.upper()
                        + "USDT&limit=100"
                        + (f"&fromId={cursor}" if cursor is not None else "")
                    )
                    wall, received = time.time(), time.monotonic()
                    require(isinstance(rows, list), "HTTP payload")
                    with self.lock:
                        if stop.is_set():
                            return
                        floor = series.last_raw
                        estimate = self.clock.estimate(received)
                        series.stats["http_requests"] += 1
                    sent = skipped = stale = 0
                    for d in rows:
                        if (
                            floor is not None
                            and isinstance(d, dict)
                            and type(d.get("l")) is int
                            and 0 <= d["l"] <= floor
                        ):
                            skipped += 1
                            continue
                        if (
                            not isinstance(d, dict)
                            or d.get("s", a.upper() + "USDT") != a.upper() + "USDT"
                            or d.get("e", "aggTrade") != "aggTrade"
                        ):
                            self.submit(stop, a, {}, "Binance HTTP", wall, received)
                            continue
                        stamp = d.get("T")
                        if (
                            estimate
                            and type(stamp) is int
                            and 10**12 <= stamp < 10**13
                            and wall
                            + estimate["offset"]
                            - stamp / 1000
                            + estimate["uncertainty"]
                            > AGE
                        ):
                            stale += 1
                            continue
                        sent += 1
                        self.submit(
                            stop,
                            a,
                            dict(d, e="aggTrade"),
                            "Binance HTTP",
                            wall,
                            received,
                        )
                    with self.lock:
                        if stop.is_set():
                            return
                        if stale and not sent and len(rows) == 100:
                            stale_page.add(a)
                        else:
                            stale_page.discard(a)
                        series.stats["http_known"] += skipped
                        series.stats["http_stale"] += stale
                        idle[a] = 0 if sent else min(3, idle[a] + 1)
                        if not sent:
                            next_http[a] = received + min(30, 5 * 2 ** idle[a])
                except Exception as exc:
                    self.note_error(stop, "http", exc)
            stop.wait(0.5)

    def monitor(self, stop):
        while not stop.is_set():
            for a in self.assets:
                with self.lock:
                    if stop.is_set():
                        return
                    v = self.snapshot(a, time.time())
                    self.availability[a].append(
                        (time.monotonic(), v["quality"], v["usable"])
                    )
            stop.wait(2)

    def availability_report(self):
        with self.lock:
            traces = {a: list(samples) for a, samples in self.availability.items()}
        result = {}
        for a, items in traces.items():
            dt = [min(3, max(0, j[0] - i[0])) for i, j in zip(items, items[1:])]
            span = items[-1][0] - items[0][0] if items else 0
            valid = sum(d for d, item in zip(dt, items) if item[2])
            result[a] = dict(
                samples=len(items),
                span_s=round(span, 2),
                observed_s=round(sum(dt), 2),
                fraction=valid / sum(dt) if sum(dt) else None,
                reasons=dict(Counter(i[1] for i in items)),
            )
        return result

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
        availability = self.availability_report()
        # Avoid holding the queue lock for all seven percentile calculations.
        with self.lock:
            generation = self.stop
            assets = self.assets
        views = {a: self.snapshot(a, time.time()) for a in assets}
        router = self.router.status() if self.router else None
        with self.lock:
            if generation is not self.stop:
                views, availability = {}, {}
            return dict(
                channel=self.channel,
                profile_error=self.profile_error,
                sync=self.clock.diagnostics(time.monotonic()),
                availability=availability,
                market_ws=router,
                transport=self.connect.status()
                if hasattr(self.connect, "status")
                else None,
                split=self.split,
                queue=self.q.qsize(),
                capacity=self.capacity,
                queue_peak=self.high_water,
                websocket=bool(self.connect),
                errors=dict(self.errors),
                feeds=views,
                contracts={a: list(v) for a, v in self.contract.items()},
                latest=dict(self.latest),
            )
