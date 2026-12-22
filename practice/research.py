"""Read-only metrics. Never pool three horizons as independent markets."""

import json
from collections import Counter
from decimal import Decimal as D
from .quant import VERSION
from .risk import account


def ratio(x, n):
    return float(x / n) if n else None


def score(rows):
    total = ties = correct = valid = signals = hits = legacy = legacy_hits = 0
    square = validated_square = ev = D(0)
    bins = {}
    for row in rows:
        if not row["winner"]:
            continue
        details = json.loads(row["details"])
        p = D(row["up"])
        y = int(row["winner"] == "UP")
        total += 1
        error = (p - y) ** 2
        square += error
        if details["forecast"]["validated"]:
            valid += 1
            validated_square += error
        ties += p == D(".5")
        correct += p != D(".5") and (p > D(".5")) == bool(y)
        bucket = bins.setdefault(str(min(9, int(p * 10))), [0, D(0), 0])
        bucket[0] += 1
        bucket[1] += p
        bucket[2] += y
        side = details["shadow"]
        if side != "ABSTER":
            signals += 1
            hits += side == row["winner"]
            ev += D(details["offers"][side]["ev"])
        if details["legacy"] != "ABSTER":
            legacy += 1
            legacy_hits += details["legacy"] == row["winner"]
    return dict(
        n=total,
        ties=ties,
        accuracy=ratio(correct, total - ties),
        brier=ratio(square, total),
        validated_n=valid,
        validated_brier=ratio(validated_square, valid),
        calibration={
            k: dict(n=n, p_mean=ratio(p, n), up_rate=ratio(y, n))
            for k, (n, p, y) in bins.items()
        },
        shadow_n=signals,
        shadow_accuracy=ratio(hits, signals),
        shadow_mean_ev_usd=ratio(ev, signals),
        legacy_n=legacy,
        legacy_accuracy=ratio(legacy_hits, legacy),
    )


def report(db, now):
    from .metrics import compare
    from .experts import prospective

    a = account(db, now)
    metrics = dict(
        phase4=compare(db, now),
        phase6=prospective(db, now),
        version=VERSION,
        pnl_micro=a["pnl"],
        drawdown_micro=a["dd"],
        max_drawdown_micro=a["worst"],
    )
    by_horizon = {}
    for h in range(3):
        rows = db.execute(
            """select f.up,f.details,o.winner from forecasts f left join outcomes o on o.cid=f.cid
            and o.observed>f.at and o.observed<=? where f.version=? and f.horizon=? and f.at<=?""",
            (now, VERSION, h, now),
        )
        by_horizon[str(h)] = score(rows)
    metrics["horizons"] = by_horizon
    metrics["pending_markets"] = db.execute(
        """select count(distinct f.cid) from forecasts f
        left join outcomes o using(cid) where o.cid is null and version=?""",
        (VERSION,),
    ).fetchone()[0]
    reasons = Counter()
    groups = {}
    count = filled = 0
    for row in db.execute(
        """select p.*,d.data from portfolio_v3 p left join diagnostics d using(id)"""
    ):
        count += 1
        if row["state"] in ("REJECTED", "CANCELLED", "EXPIRED"):
            reasons[json.loads(row["data"] or "{}").get("reason") or row["state"]] += 1
        if not row["qty"]:
            continue
        filled += 1
        band = 10 * (row["spent"] - row["fees"]) // row["qty"]
        for key in [row["asset"], f"price_{band}", f"{row['asset']}_{band}"]:
            bucket = groups.setdefault(
                key, dict(fills=0, closed=0, profitable=0, pnl_micro=0, fees_micro=0)
            )
            bucket["fills"] += 1
            pnl = row["pnl"] if row["pnl"] is not None else row["sale_pnl"]
            if row["pnl"] is not None or row["remaining"] == 0:
                bucket["closed"] += 1
                bucket["profitable"] += pnl > 0
            bucket["pnl_micro"] += pnl
            bucket["fees_micro"] += row["fees"] + row["sale_fee"]
    times = []
    veto = Counter()
    for row in db.execute("select data from decisions order by id desc limit 500"):
        d = json.loads(row[0])
        if "ms" not in d or d.get("stage") == "INTENT":
            continue
        times.append(d["ms"])
        for item in d.get("agents", []):
            if item.get("decision") == "VETO":
                veto[item["reason"]] += 1
    return dict(
        metrics,
        orders=count,
        filled=filled,
        fill_rate=ratio(filled, count),
        rejected_or_cancelled=dict(reasons),
        by_asset_and_price=groups,
        recent_scans=len(times),
        recent_mean_ms=ratio(sum(times), len(times)),
        recent_vetoes=dict(veto),
    )
