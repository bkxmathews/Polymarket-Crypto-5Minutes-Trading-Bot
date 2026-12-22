"""Isolated research venue. All writes are confined to lab_* tables."""

import json
from dataclasses import asdict
from decimal import Decimal as D
from . import capital, adaptive, emergency
from .ledger import UNIT, levels
from .exits import walk
from .market import require, number
from .strategy import audit
from .risk import control

ARMS = ("v2_signal", "phase3_signal", "adaptive", "phase5", "phase6")
MAX_DELAY = 12


def dump(obj):
    return json.dumps(obj, default=str, separators=(",", ":"), allow_nan=False)


def sweep(db, now):
    db.execute(
        """update lab_orders set state='EXPIRED',receipt='Sem confirmação no prazo'
        where state='PENDING' and (at+?<? or start+280<=?)""",
        (MAX_DELAY, now, now),
    )
    db.execute(
        "update lab_orders set sale_receipt=? where exit_plan is not null and sale_receipt is null and sold=0 and start+280<=?",
        (dump(dict(reason="Fim da janela")), now),
    )
    db.execute(
        "update lab_trials set capacity=0,observed=? where observed is null and at+?<?",
        (now, MAX_DELAY, now),
    )


def interrupt(db, why):
    db.execute(
        "update lab_orders set state='CANCELLED',receipt=? where state='PENDING'",
        (why,),
    )
    db.execute(
        "update lab_orders set sale_receipt=? where exit_plan is not null and sale_receipt is null and sold=0",
        (dump(dict(reason=why)),),
    )


def probes(db, m, h, books, c, now):
    for side, b in books.items():
        cap, _ = capital.quote(b, c)
        if cap >= b.asks[0][0]:
            db.execute(
                "insert or ignore into lab_trials values(?,?,?,?,?,?,?,?,?,?)",
                (
                    m.cid,
                    m.asset,
                    h,
                    side,
                    int(b.asks[0][0] * 10),
                    now,
                    b.stamp,
                    str(cap),
                    None,
                    None,
                ),
            )


def permitted(db, c, epoch):
    emergency.protect(db)
    mode, actual, current = control(db)
    require(
        mode == "RUN" and c == actual and current == epoch,
        "Pesquisa suspensa ou configuração alterada",
    )


def propose(db, m, books, c, epoch, now, strategy, side, amount, evidence):
    """Check independently under the same write lock used for reservation."""
    permitted(db, c, epoch)
    require(strategy in ARMS and side in books, "Braço desconhecido")
    audit(m, books["UP"], books["DOWN"], now, c)
    b = books[side]
    cap, depth = capital.quote(b, c)
    if strategy == "v2_signal":
        cap = min(cap, D(".65") // b.tick * b.tick)
    if db.execute(
        "select 1 from lab_orders where strategy=? and (cid=? or (asset=? and start=?))",
        (strategy, m.cid, m.asset, m.start),
    ).fetchone():
        return "Contrato já processado"
    a = capital.balance(db, strategy, now)
    bounds = capital.limits(a, c, m.asset)
    if type(amount) is not int or amount < UNIT or amount > min(bounds.values()):
        return "Veto de risco"
    if strategy in ("phase5", "phase6"):
        planned, details = adaptive.choose(
            db,
            m,
            books["UP"],
            books["DOWN"],
            evidence["prediction"],
            evidence["features"],
            c,
            epoch,
            now,
            a,
            evidence["latency"],
            evidence["spot"],
            challenger=strategy == "phase6",
        )
        if not planned or planned.side != side or planned.budget != amount:
            return "Veto da auditoria F5"
        evidence = dict(evidence, requested=planned.requested, review=details)
    elif strategy == "adaptive":
        p = evidence["prediction"]
        lower = p["low"] if side == "UP" else 1 - p["high"]
        if not (
            p["ready"]
            and p["train"] >= 120
            and p["validation"] == 60
            and p["down"] + p["up"] == 1
            and 0 <= p["low"] <= p["up"] <= p["high"] <= 1
            and lower - cap - m.fee * cap * (1 - cap) > number(c["edge"])
            and amount
            <= min(
                int(a["cash"] * number(c["lab_fraction"])),
                int(depth * UNIT * number(c["depth_fraction"])),
            )
            and evidence["size"]["fill_lower"] >= D(".5")
            and amount == evidence["size"]["amount"]
        ):
            return "Veto da auditoria"
    elif amount != UNIT:
        return "Controle requer US$ 1"
    if strategy in ("phase5", "phase6"):
        receipt = adaptive.fill_limit(b, cap, m.fee, amount, evidence["requested"])
    else:
        receipt = levels(dict(market=dump(asdict(m)), cap=cap, budget=amount), b)
    qty = sum(q for _, q, _, _ in receipt[1])
    if not b.minimum or qty < b.minimum * UNIT or depth * UNIT * 4 < amount:
        return "Mínimo ou liquidez insuficiente"
    if strategy == "adaptive" and receipt[0] != "FILLED":
        return "Profundidade insuficiente"
    db.execute(
        """insert into lab_orders(cid,strategy,asset,start,side,token,at,epoch,cap,budget,
      minimum,tick,stamp,rate,state,reason) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,'PENDING',?)""",
        (
            m.cid,
            strategy,
            m.asset,
            m.start,
            side,
            b.token,
            now,
            epoch,
            str(cap),
            amount,
            str(b.minimum),
            str(b.tick),
            b.stamp,
            str(m.fee),
            dump(dict(evidence=evidence, limits=bounds, ask=b.asks[0][0], planned=qty)),
        ),
    )
    return "PENDING"


def advance(db, m, books, c, epoch, now):
    audit(m, books["UP"], books["DOWN"], now, c)
    sweep(db, now)
    for r in db.execute(
        "select * from lab_trials where cid=? and observed is null", (m.cid,)
    ).fetchall():
        b = books[r["side"]]
        if b.stamp > r["stamp"] and b.stamp >= r["at"] + 0.25 and now >= b.stamp:
            capacity = int(sum(p * q for p, q in b.asks if p <= D(r["cap"])) * UNIT)
            db.execute(
                "update lab_trials set observed=?,capacity=? where cid=? and horizon=? and side=?",
                (now, capacity, m.cid, r["horizon"], r["side"]),
            )
    if control(db)[0] != "RUN":
        return
    permitted(db, c, epoch)
    for r in db.execute(
        """select * from lab_orders where cid=? and (state='PENDING'
       or (exit_plan is not null and sale_receipt is null and sold=0))""",
        (m.cid,),
    ).fetchall():
        b = books[r["side"]]
        key = (r["cid"], r["strategy"])
        sale = json.loads(r["exit_plan"]) if r["exit_plan"] else None
        t, stamp = (sale["at"], sale["stamp"]) if sale else (r["at"], r["stamp"])
        if now < t + 0.25 or b.stamp <= stamp or b.stamp < t + 0.25 or b.stamp > now:
            continue
        valid = (
            now - t <= MAX_DELAY
            and b.token == r["token"]
            and b.minimum == D(r["minimum"])
            and b.tick == D(r["tick"])
            and m.fee == D(r["rate"])
            and epoch == (sale["epoch"] if sale else r["epoch"])
        )
        if not sale:
            if valid and r["strategy"] in ("phase5", "phase6"):
                requested = json.loads(r["reason"])["evidence"]["requested"]
                state, fills = adaptive.fill_limit(
                    b, D(r["cap"]), m.fee, r["budget"], requested
                )
            elif valid:
                state, fills = levels(
                    dict(market=dump(asdict(m)), cap=r["cap"], budget=r["budget"]), b
                )
            else:
                state, fills = "CANCELLED", []
            qty = sum(x[1] for x in fills)
            spent = sum(x[2] + x[3] for x in fills)
            fees = sum(x[3] for x in fills)
            detail = dict(
                fills=fills,
                ask=b.asks[0][0],
                stamp=b.stamp,
                delay=now - t,
                reason=state if valid else "Prazo ou regras divergentes",
            )
            db.execute(
                """update lab_orders set state=?,qty=?,spent=?,fees=?,filled=?,receipt=?
                where cid=? and strategy=? and state='PENDING'""",
                (state, qty, spent, fees, now, dump(detail), *key),
            )
        else:
            result = walk(
                b,
                r["qty"],
                D(sale["floor"]),
                m.fee,
                lot=UNIT // 100 if r["strategy"] in ("phase5", "phase6") else 1,
            )
            if (
                not valid
                or result["net"] <= (D(sale["upper"]) + D(".01")) * result["sold"]
            ):
                db.execute(
                    "update lab_orders set sale_receipt=? where cid=? and strategy=?",
                    (
                        dump(
                            dict(
                                reason="Saída vetada",
                                proposal=sale,
                                bid=b.bids[0][0],
                                at=now,
                            )
                        ),
                        *key,
                    ),
                )
                continue
            db.execute(
                """update lab_orders set sold=?,credit=?,sale_fee=?,sale_at=?,sale_receipt=?
                where cid=? and strategy=? and sold=0""",
                (
                    result["sold"],
                    result["net"],
                    result["charge"],
                    now,
                    dump(result),
                    *key,
                ),
            )


def monitor(db, m, books, p, f, c, epoch, now, strategy="adaptive"):
    permitted(db, c, epoch)
    audit(m, books["UP"], books["DOWN"], now, c)
    r = db.execute(
        """select * from lab_orders where cid=? and strategy=? and qty>0
        and sold=0 and exit_plan is null and sale_receipt is null""",
        (m.cid, strategy),
    ).fetchone()
    if not r:
        return "Sem posição elegível"
    if not p["ready"] or now - r["filled"] < 10:
        return "Aguardar nova evidência"
    side = r["side"]
    sign = 1 if side == "UP" else -1
    b = books[side]
    upper = p["high"] if sign == 1 else 1 - p["low"]
    prior = D(json.loads(r["reason"])["evidence"]["prediction"][side.lower()])
    floor = max(b.tick, b.bids[0][0] - (number(c["slip"]) // b.tick) * b.tick)
    offer = walk(
        b,
        r["qty"],
        floor,
        m.fee,
        lot=UNIT // 100 if strategy in ("phase5", "phase6") else 1,
    )
    if not (
        b.minimum
        and r["qty"] >= b.minimum * UNIT
        and f["remaining"] > 32
        and f["momentum"] * sign < -max(D(".01"), f["rms"])
        and f["imbalance"] * sign < 0
        and prior - p[side.lower()] >= D(".02")
        and offer["net"] > (upper + D(".01")) * offer["sold"]
    ):
        return "Sem reversão com margem líquida"
    plan = dict(
        at=now,
        stamp=b.stamp,
        floor=floor,
        upper=upper,
        prior=prior,
        prediction=p,
        features=f,
        offer=offer,
        epoch=epoch,
        reason="Reversão e deterioração com prêmio líquido",
    )
    db.execute(
        "update lab_orders set exit_plan=? where cid=? and strategy=?",
        (dump(plan), m.cid, strategy),
    )
    return "Venda proposta"
