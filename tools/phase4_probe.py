"""Measure the installed device with a fresh, disposable ledger and public feeds."""

import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))
from practice.engine import Engine
from practice.ledger import Ledger
from practice.market import ASSETS
from practice.research import report
from practice.risk import command


def run(root, cycles):
    store = Ledger(Path(root) / "probe.sqlite")
    store.recover()
    command(store, "SAVE", dict(assets=list(ASSETS), per_order="2"))
    command(store, "RUN")
    engine = Engine(store)
    start = time.monotonic()
    timings = []
    for i in range(cycles):
        t = time.monotonic()
        interval = engine.cycle()
        timings.append(time.monotonic() - t)
        if i + 1 < cycles:
            time.sleep(max(0.5, interval - timings[-1]))
    engine.lab.cancel_streams()
    command(store, "STOP")
    with store.tx(False) as db:
        print(
            json.dumps(
                dict(
                    seconds=round(time.monotonic() - start, 3),
                    cycles=cycles,
                    mean_cycle_s=sum(timings) / cycles,
                    max_cycle_s=max(timings),
                    integrity=db.execute("pragma integrity_check").fetchone()[0],
                    samples=dict(
                        db.execute(
                            "select asset,count(*) from lab_samples group by asset"
                        )
                    ),
                    trials=db.execute(
                        "select count(*) from lab_trials where observed is not null"
                    ).fetchone()[0],
                    errors=dict(
                        db.execute(
                            "select detail,count(*) from events where kind='LAB_VETO' group by detail"
                        )
                    ),
                    shadow=[
                        list(r)
                        for r in db.execute(
                            "select strategy,state,count(*) from lab_orders group by strategy,state"
                        )
                    ],
                    metrics=report(db, time.time()),
                ),
                indent=2,
                ensure_ascii=False,
            )
        )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root:
        run(root, int(sys.argv[1]) if len(sys.argv) > 1 else 72)
