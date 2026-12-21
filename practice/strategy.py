"""Pure, chronological policy. No future labels or implicit probabilities."""

from decimal import Decimal as D
from .market import require
from .risk import money
from .ledger import Intent


def audit(m, up, down, now, c):
    up.verify(m, "UP", now)
    down.verify(m, "DOWN", now)
    require(abs(up.stamp - down.stamp) <= 4, "Livros dessincronizados")
    require(abs(up.mid + down.mid - 1) <= D(".04"), "Par incoerente")
    require(max(up.spread, down.spread) <= D(str(c["spread"])), "Spread excessivo")
    require(
        m.asset in c["assets"] and m.start + 10 <= now < m.start + 280, "Fora da janela"
    )


def analyze(m, up, down, history, now, c, epoch):
    audit(m, up, down, now, c)
    past = [p for ts, p in history if 0 < now - ts <= 60]
    prices = past + [up.mid]
    changes = [b - a for a, b in zip(prices, prices[1:])]
    momentum = prices[-1] - prices[0]
    vol = (sum((x * x for x in changes), D(0)) / max(1, len(changes))).sqrt()
    bids = sum(q for p, q in up.bids[:3])
    asks = sum(q for p, q in up.asks[:3])
    pressure = (bids - asks) / (bids + asks)
    info = dict(
        signal="ABSTER",
        momentum=momentum,
        volatility=vol,
        pressure=pressure,
        bid_volume=bids,
        ask_volume=asks,
        policy="momentum-depth-v1",
    )
    threshold = D(str(c["overrides"].get(m.asset, c["momentum"])))
    if len(past) < 3:
        return None, dict(info, reason="Coletando histórico")
    if abs(momentum) <= max(threshold, vol) or pressure * momentum <= 0:
        return None, dict(info, reason="Movimento sem confirmação")
    side = "UP" if momentum > 0 else "DOWN"
    b = up if side == "UP" else down
    price = b.asks[0][0]
    cap = min(D(str(c["price"])), price + D(str(c["slip"])))
    cap = (cap // b.tick) * b.tick
    # Break-even only. No empirical win probability is assumed.
    info["breakeven"] = cap + m.fee * cap * (1 - cap)
    if (
        price > cap
        or sum(p * q for p, q in b.asks if p <= cap) < D(str(c["stake"])) / 4
    ):
        return None, dict(info, reason="Preço ou profundidade insuficiente")
    return Intent(m, side, m.token(side), money(c["stake"]), cap, now, epoch), dict(
        info, signal=side, reason="Momentum e pressão alinhados"
    )


def check_intent(intent, m, up, down, history, now, c):
    """Recompute direction independently. Never authorize a mismatched target."""
    audit(m, up, down, now, c)
    past = [p for ts, p in history if 0 < now - ts <= 60]
    require(len(past) >= 3 and intent.market == m, "Histórico ou alvo divergente")
    side = "UP" if up.mid > past[0] else "DOWN"
    b = up if side == "UP" else down
    require(intent.side == side and intent.token == b.token, "Direção inconsistente")
    require(
        b.asks[0][0] <= intent.cap <= b.asks[0][0] + D(str(c["slip"]))
        and intent.cap % b.tick == 0,
        "Slippage inválido",
    )
