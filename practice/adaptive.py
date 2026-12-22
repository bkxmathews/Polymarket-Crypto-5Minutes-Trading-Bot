"""Prospective F5 policy. Only marketable share limits, never remote orders."""

from decimal import Decimal as D, ROUND_CEILING
from . import capital, quant, experts
from .ledger import UNIT, Intent
from .market import number, require
from .strategy import audit

LOT = UNIT // 100
TICKS = {D(t) for t in (".1", ".01", ".005", ".0025", ".001", ".0001")}
VERSION = "limit-ev-5"


def ceil(x):
    return int(x.to_integral_value(rounding=ROUND_CEILING))


def charge(q, price, rate):
    # q in microshares. Round both components against the simulated wallet.
    return ceil(q * price), ceil(q * rate * price * (1 - price))


def plan_limit(b, cap, fee, budget, cash_floor):
    require(b.tick in TICKS and cap % b.tick == 0 and 0 < cap < 1, "Tick incompatível")
    require(b.minimum and b.minimum > 0, "Mínimo CLOB ausente")
    require(0 <= fee <= 1 and type(budget) is int and budget >= 0, "Orçamento inválido")
    # The bound applies per lot, including fragmented execution across book levels.
    lot_cost = sum(charge(LOT, cap, fee))
    by_book = ceil(b.minimum * UNIT / LOT)
    by_value = ceil(D(cash_floor) / (cap * LOT))
    lots = budget // lot_cost
    return dict(
        requested=lots * LOT,
        required=max(by_book, by_value) * LOT,
        min_budget=max(by_book, by_value) * lot_cost,
        reserved=lots * lot_cost,
        minimum=b.minimum,
        tick=b.tick,
        cash_floor=cash_floor,
    )


def fill_limit(b, cap, rate, budget, requested):
    """Cross the next snapshot only. Unmatched shares are cancelled."""
    require(
        type(requested) is int
        and requested > 0
        and requested % LOT == 0
        and b.minimum
        and requested >= b.minimum * UNIT
        and b.tick in TICKS
        and cap % b.tick == 0
        and requested // LOT * sum(charge(LOT, cap, rate)) <= budget,
        "Limite inconsistente",
    )
    remaining = requested
    fills = []
    for price, size in b.asks:
        if price > cap or not remaining:
            break
        q = min(remaining, int(size * UNIT) // LOT * LOT)
        if q:
            cost, fee = charge(q, price, rate)
            fills.append([str(price), q, cost, fee])
            remaining -= q
    require(sum(x[2] + x[3] for x in fills) <= budget, "Excesso de custo")
    return ["FILLED" if not remaining else "PARTIAL" if fills else "REJECTED", fills]


def choose(
    db, m, up, down, p, f, c, epoch, now, account, latency, spot, *, challenger=False
):
    audit(m, up, down, now, c)
    result = dict(
        policy=experts.VERSION if challenger else VERSION,
        signal="ABSTER",
        offers={},
        spot=spot,
        latency_ms=latency,
    )
    if f["observations"] < 4 or f["remaining"] <= 32 or not 0 <= now - p["at"] <= 3:
        return None, dict(result, reason="Histórico, prazo ou janela insuficiente")
    if not (
        max(up.stamp, down.stamp) <= p["at"]
        and p["version"] == (experts.VERSION if challenger else quant.VERSION)
        and (
            not challenger
            or (
                p.get("ready") is True
                and p["selection"] == 60
                and p["train"] >= 120
                and p["local_n"] >= 15
                and p["score"]["log_loss"] < p["baseline"]["log_loss"]
            )
        )
        and p["validated"]
        and p["train"] >= 80
        and p["validation"] == 40
        and p["up"] + p["down"] == 1
        and 0 <= p["low"] <= p["up"] <= p["high"] <= 1
        and p["prior"] == (up.mid + 1 - down.mid) / 2
        and p.get("beats_market") is True
        and 0 <= p["model_brier"] < p["market_brier"] <= 1
    ):
        return None, dict(result, reason="Sem validação temporal superior ao consenso")
    result.update(model_brier=p["model_brier"], market_brier=p["market_brier"])
    account["correlations"] = capital.correlations(
        db, m.asset, account["assets"], p["at"]
    )
    chosen = None
    for side, b, sign in (("UP", up, 1), ("DOWN", down, -1)):
        ask = b.asks[0][0]
        cap, depth = capital.quote(b, c)
        low = p["low"] if sign == 1 else 1 - p["high"]
        prob = p[side.lower()]
        detail = result["offers"][side] = dict(
            ask=ask,
            cap=cap,
            token=b.token,
            probability=prob,
            lower=low,
            depth=depth,
            minimum=b.minimum,
        )
        if not b.minimum or b.tick not in TICKS or cap < ask or b.stamp > p["at"]:
            detail["reason"] = "Livro, tick, mínimo ou teto incompatível"
            continue
        if f["momentum"] * sign < -f["rms"] and sign * f["imbalance"] < 0:
            detail["reason"] = "Reversão adversa no contrato"
            continue
        if (
            spot.get("trend") is not None
            and spot["trend"] * sign < 0
            and sign * f["imbalance"] < 0
        ):
            detail["reason"] = "Subjacente e pressão contrários"
            continue
        capacities = capital.fill_history(db, m.asset, side, int(ask * 10), p["at"])
        size = capital.size(
            account,
            c,
            m.asset,
            cap,
            m.fee,
            low,
            p["high"] - p["low"],
            f["rms"],
            depth,
            latency,
            capacities,
            phase5=True,
        )
        plan = plan_limit(b, cap, m.fee, size["amount"], UNIT)
        cost = D(sum(charge(LOT, cap, m.fee))) / LOT
        detail.update(
            plan, size=size, ev=prob - cost, lower_ev=low - cost, reason=size["reason"]
        )
        if not size["amount"]:
            continue
        if low - cost <= number(c["edge"]):
            detail["reason"] = "EV conservador insuficiente após arredondamento"
            continue
        qty = plan["requested"]
        if qty < plan["required"]:
            detail["reason"] = "Quantidade ou valor abaixo do mínimo no orçamento"
            continue
        if fill_limit(b, cap, m.fee, plan["reserved"], qty)[0] != "FILLED":
            detail["reason"] = "Profundidade insuficiente"
            continue
        require(chosen is None, "Direções conflitantes")
        chosen = Intent(m, side, b.token, plan["reserved"], cap, p["at"], epoch, qty)
        result.update(
            signal=side,
            reason="EV conservador positivo e risco aprovado",
            first_ask=ask,
            cap=cap,
            minimum=b.minimum,
            tick=b.tick,
            planned=D(qty) / UNIT,
            eligible=depth,
            expected_per_share=prob - cost,
            breakeven=cost,
            samples=p["train"],
            budget=plan["reserved"],
        )
    if chosen is None:
        result["reason"] = " · ".join(
            side + " " + o["reason"] for side, o in result["offers"].items()
        )
    return chosen, result
