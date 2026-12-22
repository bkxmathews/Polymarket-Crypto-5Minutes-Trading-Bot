"""Time bars from observed UP midpoints. Trade volume is never inferred from depth."""

from decimal import Decimal as D
from .market import require


def bars(points, seconds, now):
    closed = {}
    for t, p in points:
        k = int(t // seconds)
        if t > now or (k + 1) * seconds > now:
            continue
        row = closed.setdefault(k, [p, p, p, p])
        row[1] = max(row[1], p)
        row[2] = min(row[2], p)
        row[3] = p
    result = []
    k = int(now // seconds) - 1
    while k in closed:
        result.append(closed[k])
        k -= 1
    return result[::-1]


def indicators(rows, n=5):
    out = dict(
        bars=len(rows), last=rows[-1] if rows else None, ema=None, rsi=None, atr=None
    )
    if len(rows) < n + 1:
        return out
    ema = rows[0][-1]
    for *_, p in rows[1:]:
        ema += 2 * (p - ema) / (n + 1)
    tr = rise = fall = D(0)
    for a, b in zip(rows[-n - 1 :], rows[-n:]):
        prev = a[-1]
        tr += max(b[1], prev) - min(b[2], prev)
        rise += max(0, b[-1] - prev)
        fall += max(0, prev - b[-1])
    out.update(
        ema=ema, atr=tr / n, rsi=100 * rise / (rise + fall) if rise + fall else None
    )
    return out


def analyze(points, now, feat, tape):
    require(all(a[0] < b[0] for a, b in zip(points, points[1:])), "Série fora de ordem")
    charts = {str(n): indicators(bars(points, n, now)) for n in (10, 30)}
    atr = charts["10"]["atr"]
    regime = (
        "insuficiente"
        if atr is None
        else (
            "volátil"
            if atr >= D(".05")
            else "tendência"
            if abs(feat["momentum"]) > 2 * atr
            else "lateral"
        )
    )
    trades = tape.get("trades", [])
    qty = sum(q for _, q, _ in trades)
    return dict(
        chart_source="CLOB UP",
        underlying=underlying(tape, now),
        charts=charts,
        regime=regime,
        trade_count=len(trades),
        vwap=sum(p * q for p, q, _ in trades) / qty if qty else None,
        flow=sum(q * sign for _, q, sign in trades) / qty if qty else None,
        volume=qty or None,
        distance=tape.get("distance"),
        spot=tape.get("spot"),
        reference=tape.get("reference"),
        source=tape.get("source", "HTTP"),
        latency_ms=tape.get("latency_ms"),
    )


def underlying(tape, now):
    """Only RTDS Chainlink ticks received by the decision cutoff."""
    points = tape.get("spot_points", [])
    frames = {str(dt): indicators(bars(points, dt, now)) for dt in (10, 30)}
    fast = frames["10"]
    trend = None
    if fast["ema"] is not None and fast["atr"] is not None:
        diff = fast["last"][-1] - fast["ema"]
        trend = 1 if diff > fast["atr"] else -1 if diff < -fast["atr"] else 0
    return dict(
        source="Chainlink RTDS" if points else None,
        charts=frames,
        trend=trend,
        spot=tape.get("spot"),
        distance=tape.get("distance"),
    )
