"""Read-only Binance stream measurements, no database or user account."""

import argparse
import json
from pathlib import Path
import sys
import time

sys.path.append(str(Path(__file__).resolve().parents[1]))
from practice import feeds, stream


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("seconds", type=int, choices=range(5, 3601), metavar="SECONDS")
    parser.add_argument("channel", choices=["trade", "aggTrade"])
    parser.add_argument("layout", choices=["multiplex", "split"])
    args = parser.parse_args()
    hub = feeds.Hub(stream.optional_connector(), args.channel, args.layout == "split")
    start, cpu = time.monotonic(), time.process_time()
    hub.configure(feeds.ASSETS)
    try:
        time.sleep(args.seconds)
        report = hub.report()
        report.update(seconds=time.monotonic() - start, cpu_s=time.process_time() - cpu)
        for item in report["feeds"].values():
            item["closed_bars"] = len(item.pop("bars"))
            item["accepted"] = item["stats"].get("accepted", 0)
            item["rejected"] = sum(item["rejections"].values())
            item["candles_started"] = item["stats"].get("candles_started", 0)
        report["totals"] = {
            key: sum(item[key] for item in report["feeds"].values())
            for key in (
                "accepted",
                "rejected",
                "candles_started",
                "closed_bars",
                "usable",
            )
        }
        report["totals"]["usable"] = int(report["totals"]["usable"])
        print(json.dumps(report, indent=2, allow_nan=False))
    finally:
        hub.configure(())
        if hasattr(hub.connect, "stop"):
            hub.connect.stop()


if __name__ == "__main__":
    main()
