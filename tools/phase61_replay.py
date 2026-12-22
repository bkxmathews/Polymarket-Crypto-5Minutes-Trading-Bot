"""Accelerated synthetic workload. Only message counts match the Android report."""

from collections import Counter
import json
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
from unittest.mock import patch

sys.path.append(str(Path(__file__).resolve().parents[1]))
from practice import feeds
from tests.test_ingestion import BASE, message


def replay(channel, count):
    hub = feeds.Hub(channel=channel)
    hub.assets = feeds.ASSETS
    hub.connected.update(hub.assets)
    hub.series = {a: feeds.Series() for a in hub.assets}
    for t in (95, 96, 97):
        hub.clock.add(BASE + 0.05, BASE, 0.1, t)
    ids = Counter()
    worker = threading.Thread(target=hub.consume, args=(hub.stop, hub.q), daemon=True)
    with patch.object(feeds, "time", SimpleNamespace(monotonic=lambda: 100 + second)):
        worker.start()
        try:
            for second in range(90):
                for j in range(count * second // 90, count * (second + 1) // 90):
                    a = hub.assets[j % 7]
                    d = message(ids[a], channel, a)
                    ids[a] += 1
                    d["E"] = d["T"] = (BASE + second) * 1000 + 123
                    frame = json.dumps(dict(stream=a + "usdt@" + channel, data=d))
                    hub.dispatch(
                        hub.stop, hub.assets, frame, BASE + second + 0.3, 100 + second
                    )
                hub.q.join()
            rows = [hub.snapshot(a, BASE + second + 0.3) for a in hub.assets]
            return dict(
                channel=channel,
                synthetic=True,
                submitted=count,
                accepted=sum(v["stats"].get("accepted", 0) for v in rows),
                rejected=sum(sum(v["rejections"].values()) for v in rows),
                usable=sum(v["usable"] for v in rows),
                consecutive=[len(v["bars"]) for v in rows],
            )
        finally:
            hub.stop.set()
            worker.join(timeout=2)


if __name__ == "__main__":
    print(json.dumps([replay("aggTrade", 1415), replay("trade", 5546)], indent=2))
