"""Read-only consistency report. Optional recheck against public CLOB outcomes."""

import argparse
from contextlib import closing
from decimal import Decimal as D
import json
from pathlib import Path
import sqlite3
import sys
import time

sys.path.append(str(Path(__file__).resolve().parents[1]))
from practice.ledger import decode, UNIT
from practice.market import get, CLOB, winner


def audit(path, official=False):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("""select p.*,d.data,r.source from portfolio_v3 p
        left join diagnostics d using(id) left join results r using(id)
        where p.qty>0 order by created""").fetchall()
    for r in rows:
        m = decode(r)
        d = json.loads(r["data"] or "{}")
        expected = None
        if r["winner"]:
            expected = (
                r["proceeds"]
                - r["spent"]
                + (r["remaining"] if r["winner"] == r["side"] else 0)
            )
        check = "não consultado"
        if official:
            try:
                live = winner(m, get(CLOB + "markets/" + m.cid), time.time())
                check = (
                    "pendente"
                    if live is None
                    else "confere"
                    if live == r["winner"]
                    else "divergente"
                )
            except Exception as exc:
                check = type(exc).__name__
        yield dict(
            market=m.slug,
            policy=d.get("policy") or "anterior",
            side=r["side"],
            identity=m.token(r["side"]) == r["token"]
            and m.cid == r["cid"]
            and m.asset == r["asset"]
            and m.start == r["start"]
            and m.start <= r["created"] < m.start + 300,
            seconds=round(r["created"] - m.start, 2),
            avg_price=round(D(r["spent"] - r["fees"]) / r["qty"], 6),
            break_even=round(D(r["spent"]) / r["qty"], 6),
            probability=d.get("entry_probability"),
            validated=d.get("entry_validated"),
            minimum=d.get("minimum"),
            planned=d.get("planned"),
            shares=D(r["qty"]) / UNIT,
            sold=D(r["sold"]) / UNIT,
            fees=D(r["fees"] + r["sale_fee"]) / UNIT,
            winner=r["winner"],
            source=r["source"],
            pnl_ok=expected == r["pnl"] if expected is not None else None,
            pnl=D(r["pnl"]) / UNIT if r["pnl"] is not None else None,
            clob=check,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--official", action="store_true")
    opts = parser.parse_args()
    for record in audit(
        Path.home() / ".poly-practice" / "practice.sqlite", opts.official
    ):
        print(json.dumps(record, default=str, ensure_ascii=False))
