"""Read-only training throughput in complete trailing wall-clock windows."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import time

sys.path.append(str(Path(__file__).resolve().parents[1]))
from practice import experts, market


def throughput(db, now):
    db.row_factory = sqlite3.Row
    summary = experts.progress(db, market.ASSETS, now)
    for a, windows in summary["by_asset"].items():
        for w in windows:
            observed = {}
            for hours in (1, 6, 24):
                start = now - hours * 3600
                attempts, vectors, labels = db.execute(
                    """
                select count(*),count(s.x),sum(case when s.x is not null and o.observed>=s.start+300
                    and o.observed<? and o.source=? then 1 else 0 end)
                from specialist_samples s left join outcomes o on o.cid=s.cid
                where s.asset=? and s.horizon=? and s.version=? and s.start>=?
                    and s.at>? and s.at<=? and s.at>=s.start and s.at<s.start+300""",
                    (
                        now,
                        experts.SOURCE,
                        a,
                        w["horizon"],
                        experts.VERSION,
                        start - 300,
                        start,
                        now,
                    ),
                ).fetchone()
                if attempts:
                    observed[str(hours)] = dict(
                        attempts=attempts,
                        vectors=vectors,
                        official_labels=labels,
                        vectors_per_wall_hour=round(vectors / hours, 3),
                    )
            w["windows_hours"] = observed
    return summary


if __name__ == "__main__":
    path = Path.home() / ".poly-practice" / "practice.sqlite"
    if not path.is_file():
        raise SystemExit("Banco ausente")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("pragma query_only=on")
        db.execute("begin")
        print(json.dumps(throughput(db, time.time()), indent=2))
