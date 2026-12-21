"""Pure, chronological policy. No future labels or implicit probabilities."""

from decimal import Decimal as D
from .market import require
from .risk import money
from .ledger import Intent


def audit(m, up, down, now, c):
    up.verify(m, "UP", now)
    down.verify(m, "DOWN", now)
    require(
        abs(up.stamp - down.stamp) <= 4,
        f"Livros dessincronizados · {abs(up.stamp - down.stamp):.2f}s > 4s",
    )
    require(
        abs(up.mid + down.mid - 1) <= D(".04"),
        f"Par incoerente · soma dos centros {up.mid + down.mid} fora de 0,96–1,04",
    )
    require(
        max(up.spread, down.spread) <= D(str(c["spread"])),
        f"Spread {max(up.spread, down.spread)} > {c['spread']}",
    )
    require(
        m.asset in c["assets"] and m.start + 10 <= now < m.start + 280,
        f"Fora da janela · {now - m.start:.1f}s · permitido de 10 a <280s",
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
    info.update(threshold=threshold, history=len(past), required=3)
    if len(past) < 3:
        return None, dict(
            info, reason=f"Coletando histórico · {len(past) + 1}/4 amostras"
        )
    if abs(momentum) <= max(threshold, vol) or pressure * momentum <= 0:
        return None, dict(info, reason="Movimento sem confirmação")
    side = "UP" if momentum > 0 else "DOWN"
    b = up if side == "UP" else down
    price = b.asks[0][0]
    cap = min(D(str(c["price"])), price + D(str(c["slip"])))
    cap = (cap // b.tick) * b.tick
    # Break-even only. No empirical win probability is assumed.
    info["breakeven"] = cap + m.fee * cap * (1 - cap)
    available = sum((p * q for p, q in b.asks if p <= cap), D(0))
    floor = D(str(c["stake"])) / 4
    info.update(
        first_ask=price,
        cap=cap,
        eligible=available,
        liquidity_floor=floor,
        minimum=b.minimum,
        tick=b.tick,
        side=side,
    )
    if price > cap:
        return None, dict(info, reason=f"Ask {price} > teto {cap}")
    if available < floor:
        return None, dict(info, reason=f"Liquidez US$ {available} < {floor} até {cap}")
    if b.minimum is not None:
        # Conservative sizing policy for practice, not an assertion about live FAK rules.
        from .ledger import preview

        qty = preview(m, b, cap, money(c["stake"]))
        info.update(planned=qty)
        if qty < b.minimum:
            return None, dict(
                info,
                reason=f"{side} · {qty} cotas possíveis < mínimo do livro {b.minimum} · sem aumentar stake",
            )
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
