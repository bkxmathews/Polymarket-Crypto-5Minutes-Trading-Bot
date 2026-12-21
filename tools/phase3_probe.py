"""Public HTTP only. Disposable SQLite. No order credentials or personal ledger."""

import json
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))
from practice.engine import Engine
from practice.ledger import Ledger
from practice.market import ASSETS
from practice.research import report
from practice.risk import command


def run(directory, cycles):
    store = Ledger(Path(directory) / "probe.sqlite")
    store.recover()
    command(store, "SAVE", dict(assets=list(ASSETS)))
    command(store, "RUN")
    engine = Engine(store)
    start = time.monotonic()
    for k in range(cycles):
        t = time.monotonic()
        interval = engine.cycle()
        if k + 1 < cycles:
            time.sleep(max(0.5, interval - (time.monotonic() - t)))
    elapsed = time.monotonic() - start
    command(store, "STOP")
    with store.tx(False) as db:
        stages = Counter()
        sources = Counter()
        for r in db.execute("select data from decisions"):
            d = json.loads(r[0])
            if "ms" in d:
                stages.update(str(x["agent"]) for x in d.get("agents", []))
        for r in db.execute("select detail from events where kind='UNDERLYING'"):
            d = json.loads(r[0])["agents"][0]
            sources[d["decision"]] += 1
        print(
            json.dumps(
                dict(
                    seconds=round(elapsed, 2),
                    cycles=cycles,
                    stages=stages,
                    underlying=sources,
                    integrity=db.execute("pragma integrity_check").fetchone()[0],
                    forecasts=dict(
                        db.execute(
                            "select asset,count(*) from forecasts group by asset"
                        )
                    ),
                    report=report(db, time.time()),
                ),
                indent=2,
                ensure_ascii=False,
            )
        )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        run(folder, int(sys.argv[1]) if len(sys.argv) > 1 else 25)
