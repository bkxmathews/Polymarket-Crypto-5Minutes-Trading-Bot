"""Measure actual loop cadence on a fresh practice ledger, public GET only."""

import sys, tempfile, threading, time, json
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))
from practice.engine import Engine
from practice.ledger import Ledger
from practice.risk import command
from practice.market import ASSETS

with tempfile.TemporaryDirectory() as root:
    s = Ledger(root + "/test.db")
    s.recover()
    command(s, "SAVE", {"assets": list(ASSETS)})
    command(s, "RUN")
    worker = Engine(s)
    wake = threading.Event()
    done = threading.Event()
    thread = threading.Thread(target=worker.loop, args=(wake, done))
    start = time.monotonic()
    thread.start()
    thread.join(float(sys.argv[1]) if len(sys.argv) > 1 else 90)
    done.set()
    wake.set()
    thread.join()
    with s.tx(False) as db:
        for row in db.execute("select asset,data from decisions order by id"):
            d = json.loads(row[1])
            if not d.get("stage"):
                print(
                    json.dumps(
                        {
                            "asset": row[0],
                            **{
                                k: d[k]
                                for k in (
                                    "start",
                                    "period",
                                    "ms",
                                    "pair_ms",
                                    "gamma_ms",
                                    "gamma_age",
                                    "deviation",
                                    "reason",
                                    "history",
                                    "signal",
                                    "confirmed",
                                    "minimum",
                                    "planned",
                                )
                                if k in d
                            },
                        },
                        ensure_ascii=False,
                    )
                )
        print(
            json.dumps(
                dict(
                    elapsed=round(time.monotonic() - start, 2),
                    orders=db.execute("select count(*) from orders").fetchone()[0],
                    integrity=db.execute("pragma integrity_check").fetchone()[0],
                )
            )
        )
