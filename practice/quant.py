"""Chronological shadow research. Quotes, estimates and realized winners are distinct."""

import json
from dataclasses import asdict
from decimal import Decimal as D
from .market import require, number
from .evaluation import wilson
from .ledger import UNIT, levels

VERSION = "paired-mid-prequential-1"


def features(m, up, down, history, now):
    past = [(t, v) for t, v in history if 0 < now - t <= 60] + [(now, up.mid)]
    changes = [(q - p, D(str(t1 - t0))) for (t0, p), (t1, q) in zip(past, past[1:])]
    require(all(dt > 0 for _, dt in changes), "Tempo inválido")
    acceleration = None
    if len(changes) >= 2:
        (a, x), (b, y) = changes[-2:]
        acceleration = 2 * (b / y - a / x) / (x + y)
    buying = sum(q for _, q in up.bids[:3])
    selling = sum(q for _, q in up.asks[:3])
    return dict(
        momentum=up.mid - past[0][1],
        observations=len(past),
        rms=(sum((x * x for x, _ in changes), D(0)) / max(1, len(changes))).sqrt(),
        acceleration=acceleration,
        buy_depth=buying,
        sell_depth=selling,
        imbalance=(buying - selling) / (buying + selling),
        remaining=round(m.start + 300 - now, 3),
        age=round(now - min(up.stamp, down.stamp), 3),
        spread=max(up.spread, down.spread),
    )


def predict(db, m, up, down, now):
    """Use market consensus as an uncalibrated baseline until labels suffice."""
    prior = (up.mid + 1 - down.mid) / 2
    horizon = int((now - m.start) // 100)
    band = int(prior * 10)
    rows = list(
        db.execute(
            """select f.start,o.observed,o.winner,f.details from forecasts f join outcomes o using(cid)
    where f.version=? and f.asset=? and f.horizon=? and f.band=? and f.start+300<=?
    and f.at>=f.start and f.at<f.start+300 and o.observed>=f.start+300 and o.observed<? and f.cid!=? order by f.start desc limit 400""",
            (VERSION, m.asset, horizon, band, now, now, m.cid),
        )
    )
    validation = rows[:40]
    train = (
        [r for r in rows[40:] if r["observed"] < validation[-1]["start"]]
        if validation
        else []
    )
    low, high, p, confidence = D(0), D(1), prior, "sem validação"
    if len(train) >= 80:
        wins = sum(r["winner"] == "UP" for r in train)
        a, b = wilson(wins, len(train))
        x, y = wilson(sum(r["winner"] == "UP" for r in validation), len(validation))
        if max(a, x) <= min(b, y):
            p = D(wins + 1) / (len(train) + 2)
            low, high = min(a, x, p), max(b, y, p)
            confidence = "intervalos compatíveis"
        else:
            confidence = "instável"
    # Evaluate the frozen training estimate on later markets at identical horizons.
    model_loss = market_loss = None
    if len(train) >= 80 and len(validation) == 40:
        refs = [
            json.loads(r["details"]).get("forecast", {}).get("prior")
            for r in validation
        ]
        if all(v is not None for v in refs):
            labels = [int(r["winner"] == "UP") for r in validation]
            model_loss = sum((p - y) ** 2 for y in labels) / 40
            market_loss = (
                sum((number(q, 0, 1) - y) ** 2 for q, y in zip(refs, labels)) / 40
            )
    return dict(
        model_brier=model_loss,
        market_brier=market_loss,
        beats_market=model_loss is not None and model_loss < market_loss,
        quality=dict(
            skew=round(abs(up.stamp - down.stamp), 3),
            age=round(now - min(up.stamp, down.stamp), 3),
            parity_error=abs(up.mid + down.mid - 1),
            spread=max(up.spread, down.spread),
        ),
        version=VERSION,
        at=now,
        horizon=horizon,
        band=band,
        prior=prior,
        up=p,
        down=1 - p,
        low=low,
        high=high,
        uncertainty=high - low,
        confidence=confidence,
        train=len(train),
        validation=len(validation),
        validated=high - low < 1,
    )


def opportunity(m, b, side, forecast, c):
    """Simulate the actual depth at decision time, plus a worst-price scenario."""
    ask = b.asks[0][0]
    cap = (min(ask + number(c["slip"]), number(c["price"])) // b.tick) * b.tick
    receipt = levels(
        dict(market=json.dumps(asdict(m), default=str), budget=UNIT, cap=cap), b
    )
    qty = sum(q for _, q, _, _ in receipt[1])
    spent = sum(cost + fee for _, _, cost, fee in receipt[1])
    lower = forecast["low"] if side == "UP" else 1 - forecast["high"]
    ev = (qty * forecast[side.lower()] - spent) / UNIT
    margin = lower - cap - m.fee * cap * (1 - cap)
    reason = "candidata"
    if ask > cap:
        reason = "preço acima do limite"
    elif not qty or b.minimum is None or qty < b.minimum * UNIT:
        reason = "quantidade insuficiente"
    elif sum(price * q for price, q in b.asks if price <= cap) < D(".25"):
        reason = "liquidez insuficiente"
    elif not forecast["validated"]:
        reason = "amostra insuficiente ou instável"
    elif margin <= 0 or ev <= 0:
        reason = "EV líquido sem margem"
    return dict(
        side=side,
        ask=ask,
        cap=cap,
        quantity=qty,
        cost=spent,
        ev=ev if qty else None,
        break_even=D(spent) / qty if qty else None,
        lower_margin=margin,
        decision="OBSERVAR" if reason == "candidata" else "ABSTER",
        reason=reason,
    )


def review(m, up, down, now, c, p, offers):
    from .strategy import audit

    audit(m, up, down, now, c)
    require(
        p["version"] == VERSION
        and p["at"] == now
        and p["up"] + p["down"] == 1
        and 0 <= p["low"] <= p["up"] <= p["high"] <= 1
        and 0 <= p["down"] <= 1,
        "Previsão incoerente",
    )
    require(p["prior"] == (up.mid + 1 - down.mid) / 2, "Referência inconsistente")
    require(
        not p["validated"] or (p["train"] >= 80 and p["validation"] == 40),
        "Amostra inválida",
    )
    approved = []
    for side, b in [("UP", up), ("DOWN", down)]:
        o = offers[side]
        require(o["ask"] == b.asks[0][0] and o["side"] == side, "Oferta divergente")
        require(o == opportunity(m, b, side, p, c), "Cálculo da oferta divergente")
        if o["decision"] == "OBSERVAR":
            require(
                p["validated"]
                and o["lower_margin"] > 0
                and o["ev"] > 0
                and o["cost"] <= UNIT
                and o["ask"] <= o["cap"] <= number(c["price"])
                and o["cap"] - o["ask"] <= number(c["slip"])
                and b.minimum
                and o["quantity"] >= b.minimum * UNIT,
                "Veto de execução",
            )
            approved.append(side)
    require(len(approved) <= 1, "Lados contraditórios")
    return approved[0] if approved else "ABSTER"


def record(db, m, p, details):
    # One observation per contract and horizon, including abstentions.
    return db.execute(
        """insert or ignore into forecasts values(?,?,?,?,?,?,?,?,?,?)""",
        (
            m.cid,
            p["horizon"],
            VERSION,
            json.dumps(asdict(m), default=str),
            m.asset,
            m.start,
            p["at"],
            p["band"],
            str(p["up"]),
            json.dumps(details, default=str),
        ),
    ).rowcount
