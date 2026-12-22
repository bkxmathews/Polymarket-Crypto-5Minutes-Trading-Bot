"""Integrated synthetic soak. Real HTTPS/SQLite/threads, fixture exchanges only."""

from datetime import datetime, timezone
import json
from pathlib import Path
import secrets
import sys
import tempfile
import threading
import time
from unittest.mock import patch
from practice import access, feeds, health, market, risk, web
from tests.samples import gamma
from tests.test_server import Browser
from tools.phase62_integrated import measure


def metadata(url):
    time.sleep(0.015)
    if not url.startswith(market.GAMMA):
        raise TimeoutError()
    slug = url.split("/")[-1]
    t = int(slug.split("-")[-1])
    i = market.ASSETS.index(slug.split("-")[0])
    return gamma() | dict(
        slug=slug,
        conditionId="0x" + format(t * 10 + i, "064x"),
        endDate=datetime.fromtimestamp(t + 300, timezone.utc).isoformat(),
        outcomePrices=[".505", ".495"],
    )


def book(m, side):
    time.sleep(0.02)
    p = 50 if side == "UP" else 51
    return market.book(
        m,
        side,
        dict(
            market=m.cid,
            asset_id=m.token(side),
            tick_size=".01",
            min_order_size=5,
            timestamp=int(time.time() * 1000),
            asks=[dict(price=p / 100, size=100)],
            bids=[dict(price=(p - 1) / 100, size=100)],
        ),
    )


class Trades:
    def __enter__(self):
        self.i = 0
        return self

    def __exit__(self, *args):
        pass

    def recv(self, timeout):
        time.sleep(0.02)
        a = market.ASSETS[self.i % 7]
        n = self.i // 7
        self.i += 1
        return json.dumps(
            dict(
                stream=a + "usdt@aggTrade",
                data=dict(
                    e="aggTrade",
                    s=a.upper() + "USDT",
                    T=int(time.time() * 1000) - 40,
                    p="100",
                    q="1",
                    a=n,
                    f=n,
                    l=n,
                    m=bool(n % 2),
                ),
            )
        )


def fetch(url):
    if url == feeds.BASE + "time":
        time.sleep(0.02)
        return dict(serverTime=int(time.time() * 1000) - 10)
    time.sleep(0.2)
    raise TimeoutError()


def run(seconds):
    with (
        tempfile.TemporaryDirectory() as tmp,
        patch("practice.stream.optional_connector", return_value=None),
        patch("practice.engine.get", metadata),
        patch("practice.engine.book", book),
        patch("practice.underlying.previous", side_effect=TimeoutError),
        patch("practice.feeds.fetch", fetch),
    ):
        root = Path(tmp)
        pw = secrets.token_urlsafe(24)
        ca = access.provision(root, pw)
        s = web.start_server(root, 0)
        s.hub.connect = lambda *args, **kw: Trades()
        threading.Thread(target=s.serve_forever, daemon=True).start()
        try:
            b = Browser(ca, s.server_port)
            assert b.login(pw)[0] == 303
            risk.command(s.store, "SAVE", risk.config(dict(assets=list(market.ASSETS))))
            risk.command(s.store, "PAUSE")
            s.wake.set()

            def ui():
                for path in ("/state", "/agents"):
                    assert b.request(path)[0] == 200

            result = measure(
                health.Probe(root, s.access, s.server_port), seconds, 2, ui
            )
            result["fixture"] = True
            with s.store.tx(False) as db:
                result["rows"] = {
                    t: db.execute("select count(*) from " + t).fetchone()[0]
                    for t in ("decisions", "specialist_samples", "orders", "lab_orders")
                }
                result["vectors"] = db.execute(
                    "select count(x) from specialist_samples"
                ).fetchone()[0]
                result["integrity"] = db.execute("pragma integrity_check").fetchone()[0]
                result["events"] = [
                    list(r)
                    for r in db.execute(
                        "select kind,count(*) from events group by kind"
                    )
                ]
            return result
        finally:
            s.done.set()
            s.wake.set()
            s.worker.join(5)
            s.shutdown()
            s.server_close()
            s.lock_file.close()


if __name__ == "__main__":
    print(json.dumps(run(int(sys.argv[1])), indent=2))
