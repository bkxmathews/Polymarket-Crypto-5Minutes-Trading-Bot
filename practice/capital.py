"""Independent shadow accounts. No access to the practice order API."""

from decimal import Decimal as D
from .risk import money, INITIAL
from .ledger import UNIT
from .market import number
from .evaluation import wilson


def positions(db, strategy, now):
    return db.execute(
        """select l.*,o.winner,o.observed from lab_orders l left join outcomes o
        on l.cid=o.cid and o.observed>=l.start+300 and o.observed<=?
        where l.strategy=? and l.at<=? order by l.at,l.cid""",
        (now, strategy, now),
    )


def flows(r):
    basis = 0
    if r["sold"]:
        basis = r["spent"] * r["sold"] // r["qty"]
        yield r["sale_at"], r["credit"] - basis
    if r["winner"] and r["qty"] > r["sold"]:
        payout = r["qty"] - r["sold"] if r["winner"] == r["side"] else 0
        yield r["observed"], payout - (r["spent"] - basis)


def balance(db, strategy, now):
    capital = peak = INITIAL
    exposure = slots = loss = worst = 0
    assets = {}
    realized = []
    for r in positions(db, strategy, now):
        realized.extend(flows(r))
        risk = 0
        if r["state"] == "PENDING":
            risk = r["budget"]
        elif not r["winner"] and r["qty"]:
            risk = r["spent"] - r["spent"] * r["sold"] // r["qty"]
        if risk:
            slots += 1
            exposure += risk
            assets[r["asset"]] = assets.get(r["asset"], 0) + risk
    for t, pnl in sorted(realized):
        capital += pnl
        peak = max(peak, capital)
        worst = max(worst, peak - capital)
        if t // 86400 == now // 86400:
            loss += max(0, -pnl)
    return dict(
        capital=capital,
        cash=capital - exposure,
        exposure=exposure,
        loss=loss,
        dd=peak - capital,
        worst=worst,
        assets=assets,
        slots=slots,
    )


def limits(a, c, asset):
    return dict(
        per_order=money(c["per_order"]),
        cash=a["cash"] // 2,
        total=money(c["total"]) - a["exposure"],
        asset=money(c["per_asset"]) - a["assets"].get(asset, 0),
        daily=money(c["daily"]) - a["loss"] - a["exposure"],
        drawdown=money(c["drawdown"]) - a["dd"] - a["exposure"],
        slots=INITIAL if a["slots"] < c["slots"] else 0,
    )


def fill_history(db, asset, side, band, now):
    # Capacity is the later executable notional up to the previous cap, before fees.
    return [
        r[0]
        for r in db.execute(
            """select capacity from lab_trials
        where asset=? and side=? and band=? and observed<? order by observed desc limit 200""",
            (asset, side, band, now),
        )
    ]


def size(
    a,
    c,
    asset,
    price,
    rate,
    lower,
    uncertainty,
    rms,
    depth,
    latency,
    capacities,
    *,
    phase5=False,
):
    cost = price + rate * price * (1 - price)
    edge = lower - cost
    bounds = limits(a, c, asset)
    if not all(v.is_finite() for v in (cost, lower, uncertainty, rms, depth)) or not (
        0 < cost < 1
        and 0 <= lower <= 1
        and 0 <= uncertainty <= 1
        and min(rms, depth, latency) >= 0
    ):
        raise ValueError("Parâmetro financeiro inválido")
    # Unknown pairs and repeat positions are charged as fully dependent.
    kelly = max(D(0), edge / (1 - cost))
    weights = a.get("correlations", {})
    cluster = 1 + a["slots"] - len(weights) + sum(r["weight"] for r in weights.values())
    fraction = (
        min(
            number(c["risk_fraction" if phase5 else "lab_fraction"]),
            kelly * number(c["kelly"]),
        )
        * (1 - uncertainty)
        / (1 + 10 * rms)
        / cluster
    )
    bounds.update(
        kelly=int(a["cash"] * fraction),
        depth=int(depth * UNIT * number(c["depth_fraction"])),
    )
    amount = max(0, min(bounds.values())) // 10000 * 10000
    n = len(capacities)
    wins = sum(x >= max(UNIT, amount) for x in capacities)
    fill = wilson(wins, n)[0] if n >= 20 else None
    info = dict(
        bounds=bounds,
        kelly=kelly,
        fraction=fraction,
        cluster=cluster,
        correlations=weights,
        n=n,
        fill_lower=fill,
        conservative_edge=edge,
        proposed=amount,
        amount=0,
    )
    if latency > 2000:
        return dict(info, reason="Latência acima de 2 s")
    if edge <= number(c["edge"]):
        return dict(info, reason="Margem conservadora insuficiente")
    if amount < UNIT:
        return dict(info, reason="Orçamento abaixo de US$ 1")
    if fill is None or fill < D(".50"):
        return dict(info, reason="Execução sem suporte histórico")
    return dict(info, amount=amount, reason="Kelly fracionado limitado")


def quote(b, c):
    cap = (min(number(c["price"]), b.asks[0][0] + number(c["slip"])) // b.tick) * b.tick
    depth = sum((p * q for p, q in b.asks if p <= cap), D(0))
    return cap, depth


def pair_cost(m, up, down, c):
    legs = [quote(b, c) for b in (up, down)]
    prices = [p for p, _ in legs]
    cost = sum(p + m.fee * p * (1 - p) for p in prices)
    eligible = all(
        d > 0 and b.minimum and d >= p * b.minimum
        for (p, d), b in zip(legs, (up, down))
    )
    return dict(
        cost_at_caps=cost,
        depth_ok=bool(eligible),
        candidate=bool(eligible and cost < 1),
        executable=False,
        reason="Sem garantia atômica para as duas pernas",
    )


def correlations(db, asset, held, now):
    """Conservative absolute phi for aligned, already observed binary resolutions."""
    result = {}
    for other in held:
        if other == asset:
            result[other] = dict(n=0, weight=D(1))
            continue
        pairs = db.execute(
            """select a.start,x.winner='UP',y.winner='UP'
           from lab_samples a join lab_samples b on a.start=b.start and b.version=a.version
           join outcomes x on x.cid=a.cid join outcomes y on y.cid=b.cid
           where a.asset=? and b.asset=? and x.observed<? and y.observed<?
           and min(x.observed,y.observed)>=a.start+300
           group by a.start having count(distinct a.cid)=1 and count(distinct b.cid)=1
           order by a.start desc limit 240""",
            (asset, other, now, now),
        ).fetchall()
        n = len(pairs)
        i = sum(x for _, x, y in pairs)
        j = sum(y for _, x, y in pairs)
        both = sum(x * y for _, x, y in pairs)
        denominator = D(i * (n - i) * j * (n - j)).sqrt()
        phi = D(n * both - i * j) / denominator if n >= 60 and denominator else None
        # Shrink towards full dependence. Never count negative correlation as a hedge.
        weight = D(1) if phi is None else (1 + abs(phi)) / 2
        result[other] = dict(n=n, phi=phi, weight=weight)
    return result
