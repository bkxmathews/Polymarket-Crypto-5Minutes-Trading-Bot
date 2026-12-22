"""One simulated, bounded IOC sale per position. No remote write path."""

import json
import time
from decimal import Decimal as D, ROUND_CEILING
from .market import require, number
from .ledger import UNIT, event, decode
from .risk import control
from .emergency import protect
from .quant import VERSION


def walk(b, qty, floor, rate, *, lot=1):
    rows = []
    remaining = qty
    for price, size in b.bids:
        if price < floor or remaining <= 0:
            break
        q = min(remaining, int(size * UNIT)) // lot * lot
        gross = int(q * price)
        charge = int(
            (q * price * (1 - price) * rate).to_integral_value(rounding=ROUND_CEILING)
        )
        if gross <= charge:
            continue
        rows.append([str(price), q, gross, charge])
        remaining -= q
    return dict(
        sold=qty - remaining,
        net=sum(g - f for _, _, g, f in rows),
        charge=sum(f for _, _, _, f in rows),
        fills=rows,
    )


def position(db, cid):
    return db.execute(
        """select p.*,d.data evidence from portfolio_v3 p
        left join diagnostics d using(id) where p.cid=? and p.qty>0
        and p.pnl is null and p.sold=0""",
        (cid,),
    ).fetchone()


def plan(pos, m, b, p, feat, c, now):
    side = pos["side"]
    b.verify(m, side, now)
    sign = 1 if side == "UP" else -1
    entry = json.loads(pos["evidence"] or "{}")
    prior = entry.get("entry_probability")
    if (
        entry.get("entry_validated") is not True
        or entry.get("entry_model") != VERSION
        or p["version"] != VERSION
    ):
        prior = None
    upper = p["high"] if sign == 1 else 1 - p["low"]
    current = p[side.lower()]
    floor = max(b.tick, b.bids[0][0] - (number(c["slip"]) // b.tick) * b.tick)
    lot = UNIT // 100 if entry.get("requested") else 1
    proceeds = walk(b, pos["qty"], floor, m.fee, lot=lot)
    qty = proceeds["sold"]
    basis = pos["spent"] * qty // pos["qty"]
    # Compare net sale credit to an optimistic estimate of holding a share.
    edge = D(proceeds["net"]) - upper * qty
    info = dict(
        decision="MANTER",
        floor=floor,
        net=proceeds["net"],
        sellable=qty,
        lot=lot,
        bid=b.bids[0][0],
        upper=upper,
        entry=prior,
        current=current,
        edge_micro=edge,
        realizable=proceeds["net"] - basis,
        maximum_loss=pos["spent"],
        remaining=feat["remaining"],
    )
    if entry.get("requested") and not p.get("beats_market"):
        reason = "Validação inferior ao consenso"
    elif not p["validated"] or prior is None or not 0 <= D(prior) <= 1:
        reason = "Sem validação ou referência de entrada"
    elif not (20 <= feat["remaining"] <= 270 and now - pos["created"] >= 10):
        reason = "Janela ou espera mínima"
    elif not b.minimum or pos["qty"] < b.minimum * UNIT or not qty:
        reason = "Liquidez ou tamanho"
    elif (
        feat["observations"] < 4
        or sign * feat["momentum"] >= -max(feat["rms"], D(".01"))
        or sign * feat["imbalance"] >= 0
    ):
        reason = "Sem reversão confirmada"
    elif D(prior) - current < D(".02"):
        reason = "Previsão sem deterioração suficiente"
    elif edge <= D(".01") * qty:
        reason = "Vantagem líquida insuficiente"
    else:
        info["decision"] = "VENDER"
        reason = "Reversão e vantagem sobre retenção acima de 0,01 por cota"
    return dict(info, reason=reason)


def execute(store, m, b, p, feat, epoch, expected, original, now=None):
    """Recheck version, inventory, signal, bids and net edge inside the transaction."""
    with store.tx() as db:
        protect(db)
        now = time.time() if now is None else now
        mode, c, version = control(db)
        require(
            mode == "RUN" and epoch == version and c["adaptive_exit"] is True,
            "Saída desativada",
        )
        pos = position(db, m.cid)
        require(
            pos and decode(pos) == m and pos["asset"] in c["assets"],
            "Sem posição elegível",
        )
        side = pos["side"]
        b.verify(m, side, now)
        require(
            expected["decision"] == "VENDER"
            and 0 <= now - p["at"] <= 3
            and now < m.start + 280,
            "Proposta expirada",
        )
        require(
            b.stamp >= p["at"] - 2
            and b.stamp > original.stamp
            and b.tick == original.tick
            and b.minimum == original.minimum
            and b.spread <= number(c["spread"]),
            "Livro de venda inválido",
        )
        require(
            p["validated"]
            and p["train"] >= 80
            and p["validation"] == 40
            and p["up"] + p["down"] == 1
            and 0 <= p["low"] <= p["up"] <= p["high"] <= 1,
            "Previsão inválida",
        )
        if json.loads(pos["evidence"] or "{}").get("requested"):
            require(
                p["at"] + 0.25 <= b.stamp <= now,
                "Venda exige nova cotação após latência",
            )
        current = plan(pos, m, b, p, feat, c, now)
        require(current["decision"] == "VENDER", "Reavaliação vetou saída")
        receipt = walk(
            b,
            pos["qty"],
            max(expected["floor"], current["floor"]),
            m.fee,
            lot=current["lot"],
        )
        q = receipt["sold"]
        require(
            q > 0 and receipt["net"] > (current["upper"] + D(".01")) * q,
            "Sem bids elegíveis com vantagem",
        )
        basis = max(1, pos["spent"] * q // pos["qty"])
        require(q == pos["qty"] or basis < pos["spent"], "Arredondamento da base")
        db.execute(
            "insert into sales values(?,?,?,?,?,?,?)",
            (
                pos["id"],
                now,
                q,
                basis,
                receipt["net"],
                receipt["charge"],
                json.dumps(receipt),
            ),
        )
        event(db, "SELL_PARTIAL" if q < pos["qty"] else "SELL_FILLED", pos["id"])
        return receipt


def reconcile(db):
    """Validate committed sale totals against individual fills before resuming."""
    for row in db.execute("""select s.*,p.market,p.qty,p.spent,p.created from sales s
                         join positions p using(id)"""):
        m = decode(row)
        receipt = json.loads(row["receipt"])
        previous = D(1)
        sold = net = fee = 0
        for raw, q, gross, charge in receipt["fills"]:
            price = number(raw)
            require(
                0 < price < previous
                and type(q) is int
                and q > 0
                and gross == int(price * q)
                and gross > charge
                and charge
                == int(
                    (q * price * (1 - price) * m.fee).to_integral_value(
                        rounding=ROUND_CEILING
                    )
                ),
                "Preenchimento de venda inconsistente",
            )
            previous = price
            sold += q
            net += gross - charge
            fee += charge
        require(
            0 < sold <= row["qty"]
            and row["created"] <= row["at"] < m.start + 280
            and row["basis"] == max(1, row["spent"] * sold // row["qty"])
            and all(
                row[k] == receipt[k] == v
                for k, v in (("sold", sold), ("net", net), ("charge", fee))
            ),
            "Recibo de venda inconsistente",
        )
