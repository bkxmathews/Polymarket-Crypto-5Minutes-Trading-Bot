"""Bound public HTTP fan-out across engine, refresh, labels and feeds."""

from collections import Counter
from contextlib import contextmanager
from email.utils import parsedate_to_datetime
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit


class CoolingDown(OSError):
    pass


def retry_seconds(value):
    try:
        if str(value).isdigit():
            return max(1, int(value))
        return max(1, parsedate_to_datetime(value).timestamp() - time.time())
    except (ValueError, TypeError, OverflowError, AttributeError):
        return 30


class Gate:
    def __init__(self, limit):
        self.lock = threading.Lock()
        self.slots = threading.BoundedSemaphore(limit)
        self.stats = Counter()
        self.until = 0
        self.failures = 0

    def check(self):
        if time.monotonic() < self.until:
            self.stats["deferred"] += 1
            raise CoolingDown("Provider cooldown")

    @contextmanager
    def request(self):
        with self.lock:
            self.check()
        if not self.slots.acquire(timeout=1):
            with self.lock:
                self.stats["busy"] += 1
            raise CoolingDown("Provider busy")
        try:
            with self.lock:
                self.check()
                self.stats["requests"] += 1
                self.stats["active"] += 1
                self.stats["peak"] = max(self.stats["peak"], self.stats["active"])
            try:
                yield
            except OSError as exc:
                with self.lock:
                    code = getattr(exc, "code", None)
                    self.stats[str(code or type(exc).__name__)] += 1
                    delay = 0
                    if isinstance(exc, HTTPError) and code in (418, 429, 503):
                        delay = retry_seconds((exc.headers or {}).get("Retry-After"))
                    if code is None or code >= 500 or code in (418, 429):
                        self.failures = min(7, self.failures + 1)
                        if self.failures >= 3:
                            delay = max(delay, 2 ** (self.failures - 2))
                        self.until = max(self.until, time.monotonic() + delay)
                raise
            else:
                with self.lock:
                    self.failures = 0
            finally:
                with self.lock:
                    self.stats["active"] -= 1
        finally:
            self.slots.release()

    def report(self):
        with self.lock:
            return dict(
                self.stats, cooldown_s=round(max(0, self.until - time.monotonic()), 2)
            )


GATES = {
    name: Gate(n)
    for name, n in {
        "gamma-api.polymarket.com": 3,
        "clob.polymarket.com": 6,
        "api.binance.com": 2,
        "api.exchange.coinbase.com": 1,
    }.items()
}


def gate(req):
    return GATES[urlsplit(req.full_url).hostname]


def report():
    return {name: g.report() for name, g in GATES.items()}
