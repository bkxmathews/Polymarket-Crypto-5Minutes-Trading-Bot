"""Optional offline transport test using a temporary loopback WebSocket publisher."""

import json
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dataclasses import replace

from websockets.sync.client import connect
from websockets.sync.server import serve

from practice.stream import MARKET, Tape
from tests.samples import m


def replay():
    market = replace(m, start=int(time.time()) - 10)
    tape = Tape(market)
    seen = []

    def handler(ws):
        subscription = json.loads(ws.recv(timeout=2))
        assert subscription == dict(type="market", assets_ids=[market.up, market.down])
        seen.append(subscription["type"])
        if len(seen) == 1:
            ws.close()
            return
        ws.send(
            json.dumps(
                dict(
                    event_type="last_trade_price",
                    market=m.cid,
                    asset_id=m.up,
                    side="BUY",
                    price=".4",
                    size="3",
                    timestamp=int(time.time() * 1000),
                )
            )
        )
        tape.closed.wait(3)

    with serve(handler, "127.0.0.1", 0) as server:
        url = "ws://127.0.0.1:" + str(server.socket.getsockname()[1])

        def fixture(endpoint, **options):
            assert endpoint == MARKET
            return connect(url, proxy=None, **options)

        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        worker = threading.Thread(
            target=tape.run, args=(fixture, "market"), daemon=True
        )
        worker.start()
        try:
            assert tape.wake.wait(6)
            assert len(seen) == 2
            assert len(tape.snapshot(time.time(), None)["trades"]) == 1
            assert tape.snapshot(time.time() + 10, None)["source"] == "HTTP"
        finally:
            tape.closed.set()
            server.shutdown()
            worker.join(3)
        assert not worker.is_alive()
        print(
            "OK loopback disconnect, reconnect, subscription, event and stale fallback"
        )


if __name__ == "__main__":
    replay()
