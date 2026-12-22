"""Optional public event notifications. Never build a book from unsequenced deltas."""

import json
import threading
import time
from collections import deque
from decimal import Decimal as D
from pathlib import Path
from .market import require, number, MAX_AGE

MARKET = "wss://ws-subscriptions-clob.polymarket.com/ws/market"


class Tape:
    def __init__(self, m):
        self.m = m
        self.lock = threading.Lock()
        self.trades = deque(maxlen=2048)
        self.spot = None
        self.points = deque(maxlen=2048)
        self.reference = None
        self.last = {}
        self.wake = threading.Event()
        self.errors = {}
        self.closed = threading.Event()

    def receive(self, data, now):
        with self.lock:
            spot = data.get("topic") == "crypto_prices_chainlink"
            d = data["payload"] if spot else data
            stamp = int(d["timestamp"]) / 1000
            require(
                self.m.start <= stamp <= now < self.m.start + 300
                and now - stamp <= MAX_AGE,
                "Evento expirado",
            )
            if spot:
                require(d["symbol"].lower() == self.m.asset + "/usd", "Ativo incorreto")
                key = "spot"
            else:
                require(d["market"] == self.m.cid, "Condição incorreta")
                kind = d["event_type"]
                if kind not in ("book", "price_change", "last_trade_price"):
                    return
                ids = (
                    [x["asset_id"] for x in d["price_changes"]]
                    if kind == "price_change"
                    else [d["asset_id"]]
                )
                require(
                    ids and set(ids) <= {self.m.up, self.m.down}, "Token divergente"
                )
                key = "market"
            require(stamp >= self.last.get(key, (0, 0))[0], "Evento regrediu")
            if spot:
                self.spot = number(d["value"], D(".00000001"))
                if not self.points or self.points[-1][0] < stamp:
                    self.points.append((stamp, self.spot, now))
            elif kind == "last_trade_price" and d["asset_id"] == self.m.up:
                trade = (
                    stamp,
                    number(d["price"], D(".000001"), D(".999999")),
                    number(d["size"], D(".000001")),
                    {"BUY": 1, "SELL": -1}[d["side"]],
                )
                if trade not in self.trades:
                    self.trades.append(trade)
            self.last[key] = (stamp, now)
            self.errors.pop(key, None)
            if not spot:
                self.wake.set()

    def snapshot(self, now, reference):
        with self.lock:
            active = {
                k: v
                for k, v in self.last.items()
                if v[1] <= now and 0 <= now - v[0] <= MAX_AGE
            }
            out = dict(
                source="HTTP+WS" if "market" in active else "HTTP",
                latency_ms={k: round((r - t) * 1000) for k, (t, r) in active.items()},
                errors=self.errors.copy(),
            )
            if "market" in active:
                out["trades"] = [
                    (p, q, s) for t, p, q, s in self.trades if 0 <= now - t <= 60
                ]
            if "spot" in active:
                out["spot"] = self.spot
                out["spot_points"] = [
                    (t, v) for t, v, received in self.points if t <= received <= now
                ]
                if reference is None and self.reference and self.reference[1] <= now:
                    reference = self.reference[0]
                if reference is not None:
                    ref = number(reference, D(".00000001"))
                    out.update(reference=ref, distance=self.spot / ref - 1)
            return out

    def run(self, connect, channel):
        require(channel == "market", "RTDS de preços retirado")
        sub = dict(type="market", assets_ids=[self.m.up, self.m.down])
        delay = 1
        while not self.closed.is_set() and time.time() < self.m.start + 300:
            try:
                with connect(
                    MARKET,
                    open_timeout=4,
                    close_timeout=1,
                    max_size=1000000,
                    ping_interval=10,
                ) as ws:
                    ws.send(json.dumps(sub))
                    received = heartbeat = time.monotonic()
                    while not self.closed.is_set() and time.time() < self.m.start + 300:
                        if time.monotonic() - received > 20:
                            raise TimeoutError("Sem atualização")
                        if time.monotonic() - heartbeat >= 5:
                            ws.send("PING")
                            heartbeat = time.monotonic()
                        raw = ws.recv(timeout=8)
                        if raw == "PONG":
                            continue
                        message = json.loads(raw, parse_float=D)
                        for d in message if isinstance(message, list) else [message]:
                            self.receive(d, time.time())
                            received = time.monotonic()
                            delay = 1
            except Exception as exc:
                with self.lock:
                    self.last.pop(channel, None)
                    self.trades.clear()
                    self.errors[channel] = type(exc).__name__
                self.closed.wait(delay)
                delay = min(delay * 2, 30)


class Router:
    """One persistent market socket, with token subscription changes at rollover."""

    def __init__(self, connect):
        self.connect = connect
        self.lock = threading.Lock()
        self.tapes = {}
        self.closing = threading.Event()
        self.thread = None
        self.error = None
        self.failures = 0
        self.received = None

    def status(self):
        with self.lock:
            return dict(
                enabled=bool(self.connect),
                subscriptions=len(self.tapes),
                failures=self.failures,
                error=self.error,
                last_s=time.monotonic() - self.received if self.received else None,
            )

    def update(self, tapes):
        if not self.connect:
            return
        with self.lock:
            self.tapes = {t.m.cid: t for t in tapes}
            if not self.tapes:
                self.closing.set()
            elif not self.thread or self.closing.is_set() or not self.thread.is_alive():
                self.closing = threading.Event()
                self.thread = threading.Thread(
                    target=self.run, args=(self.closing,), daemon=True
                )
                self.thread.start()

    def run(self, done):
        delay = 1
        while not done.is_set():
            try:
                with self.connect(
                    MARKET,
                    open_timeout=4,
                    close_timeout=1,
                    max_queue=16,
                    max_size=1000000,
                    ping_interval=15,
                    ping_timeout=10,
                ) as ws:
                    active = set()
                    ping = last = time.monotonic()
                    connected_at = last
                    while not done.is_set():
                        with self.lock:
                            tapes = self.tapes.copy()
                        tokens = {
                            token
                            for t in tapes.values()
                            for token in (t.m.up, t.m.down)
                        }
                        if not active:
                            ws.send(
                                json.dumps(
                                    dict(type="market", assets_ids=sorted(tokens))
                                )
                            )
                        else:
                            for op, ids in (
                                ("subscribe", tokens - active),
                                ("unsubscribe", active - tokens),
                            ):
                                if ids:
                                    ws.send(
                                        json.dumps(
                                            dict(operation=op, assets_ids=sorted(ids))
                                        )
                                    )
                        active = tokens
                        now = time.monotonic()
                        if now - last > 25:
                            raise TimeoutError()
                        if now - ping >= 8:
                            ws.send("PING")
                            ping = now
                        try:
                            raw = ws.recv(timeout=1)
                        except TimeoutError:
                            continue
                        last = time.monotonic()
                        self.received = last
                        if raw == "PONG":
                            continue
                        payload = json.loads(raw, parse_float=D)
                        for item in payload if isinstance(payload, list) else [payload]:
                            t = tapes.get(item.get("market"))
                            if t and not t.closed.is_set():
                                try:
                                    t.receive(
                                        item, getattr(ws, "received", (time.time(),))[0]
                                    )
                                    if last - connected_at >= 30:
                                        delay = 1
                                    self.error = None
                                except (ValueError, TypeError, KeyError) as exc:
                                    with t.lock:
                                        t.errors["market"] = type(exc).__name__
            except Exception as exc:
                from .feeds import failure

                with self.lock:
                    if done.is_set():
                        return
                    self.error = failure(exc)
                    self.failures += 1
                    for tape in self.tapes.values():
                        with tape.lock:
                            tape.last.pop("market", None)
                            tape.trades.clear()
                            tape.errors["market"] = self.error
                done.wait(delay)
                delay = min(30, delay * 2)


def optional_connector():
    root = Path.home() / ".poly-practice" / "stream"
    if not (root / "enabled").is_file():
        return None
    from .transport import Broker

    return Broker(root) if (root / "websockets").is_dir() else None
