"""Run a fixed public simulation in a new temporary SQLite database."""

import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))
from practice.engine import Engine
from practice.ledger import Ledger
from practice.risk import command
from practice.market import ASSETS


def run(cycles=36):
    s = Ledger(tempfile.mkdtemp() + "/db")
    print("Local temporary ledger", s.path, file=sys.stderr)
    s.recover()
    command(s, "SAVE", dict(assets=list(ASSETS)))
    command(s, "RUN")
    engine = Engine(s)
    start = time.monotonic()
    for k in range(cycles):
        if k:
            time.sleep(8)
        engine.cycle()
        with s.tx(False) as db:
            latest = db.execute(
                "select asset,data from decisions where id in (select max(id) from decisions group by asset)"
            )
            print(
                round(time.monotonic() - start, 2),
                [(a, json.loads(d)["reason"]) for a, d in latest],
                flush=True,
            )
    command(s, "STOP")
    with s.tx(False) as db:
        print(
            [
                tuple(r)
                for r in db.execute("select state,count(*) from orders group by state")
            ],
            db.execute("select count(*) from results").fetchone()[0],
            db.execute("pragma integrity_check").fetchone()[0],
        )


if __name__ == "__main__":
    run(int(sys.argv[1]) if len(sys.argv) > 1 else 36)
