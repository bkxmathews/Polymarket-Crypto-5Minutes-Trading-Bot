import json
from decimal import Decimal as D
from .ledger import OPEN, UNIT, event
from . import emergency
from .market import ASSETS, number, require

DEFAULT = dict(
    assets=["btc"],
    stake="1",
    per_order="4",
    per_asset="4",
    risk_fraction="0.05",
    lab_fraction="0.025",
    kelly="0.25",
    edge="0.01",
    depth_fraction="0.25",
    total="5",
    daily="5",
    drawdown="10",
    slots=4,
    spread="0.04",
    slip="0.02",
    price="0.99",
    momentum="0.02",
    interval=5,
    overrides={},
    adaptive_exit=False,
)
INITIAL = 100 * UNIT


def money(raw):
    value = number(raw, D(".01"), 100) * UNIT
    require(value == int(value), "Precisão inválida")
    return int(value)


def config(raw, *, stored=False):
    require(
        type(raw) is dict and raw.keys() <= DEFAULT.keys(), "Configuração desconhecida"
    )
    # Old sparse profiles inherit historical ceilings. Saving settings is explicit.
    legacy = dict(per_order="1", per_asset="2", price="0.65") if stored else {}
    c = {**DEFAULT, **legacy, **raw}
    if "per_asset" not in raw and money(c["total"]) < money(c["per_asset"]):
        c["per_asset"] = c["total"]
    if "per_order" not in raw and money(c["per_asset"]) < money(c["per_order"]):
        c["per_order"] = c["per_asset"]
    for name, hi in (
        ("risk_fraction", ".1"),
        ("lab_fraction", ".1"),
        ("kelly", ".5"),
        ("edge", ".2"),
        ("depth_fraction", ".5"),
    ):
        number(c[name], D(".001"), D(hi))
    a = c["assets"]
    require(
        type(a) is list and a and len(set(a)) == len(a) and set(a) <= set(ASSETS),
        "Ativos inválidos",
    )
    for k in ["stake", "per_order", "per_asset", "total", "daily", "drawdown"]:
        money(c[k])
    require(
        money(c["stake"])
        <= money(c["per_order"])
        <= money(c["per_asset"])
        <= money(c["total"]),
        "Limites incompatíveis",
    )
    for k, lo, hi in [("slots", 1, 20), ("interval", 4, 60)]:
        require(
            type(c[k]) is int and lo <= c[k] <= hi, "Intervalo ou posições inválidas"
        )
    for k, hi in [
        ("spread", ".2"),
        ("slip", ".1"),
        ("price", ".99"),
        ("momentum", ".5"),
    ]:
        number(c[k], 0, D(hi))
    require(
        type(c["overrides"]) is dict and set(c["overrides"]) <= set(ASSETS),
        "Ajuste por ativo inválido",
    )
    for val in c["overrides"].values():
        number(val, D(".001"), D(".5"))
    require(type(c["adaptive_exit"]) is bool, "Opção de saída inválida")
    if not stored:
        require(money(c["stake"]) == UNIT, "Controle V2 exige US$ 1")
    return c


def control(db):
    r = db.execute("select * from control").fetchone()
    gate = getattr(db, "gate", None)
    mode = "KILL" if gate and gate.status()["blocked"] else r["mode"]
    return mode, config(json.loads(r["config"]), stored=True), r["epoch"]


def command(
    store,
    action,
    settings=None,
    *,
    origin="Processo local",
    ticket=None,
    expected_epoch=None,
):
    if action == "KILL":
        return store.stop_admissions(origin)
    with store.tx() as db:
        if action != "RESET":
            emergency.protect(db)
        mode, c, epoch = control(db)
        if expected_epoch is not None:
            require(
                type(expected_epoch) is int and expected_epoch == epoch,
                "Controle alterado. Atualize o painel.",
            )
        mode_before = mode
        require(
            action in ("RUN", "STOP", "PAUSE", "RESET", "SAVE"),
            "Comando inválido",
        )
        if action == "SAVE":
            require(mode != "RUN", "Pause antes de configurar")
            c = config(settings)
        elif action == "RESET":
            state = store.gate.inspect()
            require(
                mode == "KILL"
                and state["blocked"]
                and state["persisted"]
                and state["recorded"]
                and not state["publishing"]
                and ticket == state["ticket"]
                and db.execute("select mode from control").fetchone()[0] == "KILL"
                and db.execute("select ticket from emergency_guard").fetchone()[0]
                == state["incident"],
                "Emergência alterada ou pendente",
            )
            clear = emergency._record("CLEAR", "Desarme autenticado")
            db.execute("update emergency_guard set ticket=?", (clear["id"],))
            mode = "STOP"
        else:
            require(mode != "KILL", "Emergência bloqueada")
            if action == "RUN":
                require(
                    money(c["stake"]) == UNIT,
                    "Salve os parâmetros para atualizar o controle V2",
                )
            mode = action
        from .paper import interrupt

        interrupt(db, "Controle · " + action)
        if mode != "RUN":
            db.execute(
                "update orders set state='CANCELLED' where state in ('RESERVED','ACK')"
            )
        db.execute(
            "update control set mode=?,config=?,epoch=?",
            (mode, json.dumps(c), epoch + 1),
        )
        detail = f"{origin} · anterior {mode_before} · versão {epoch + 1}"
        if action == "RESET":
            detail += " · STOP gravado, desarme sujeito à confirmação independente"
        event(db, action, detail)
    if action == "RESET":
        try:
            store.gate.reset(ticket, clear)
        except emergency.Blocked:
            # STOP was committed, but the independent release failed or lost
            # to a newer KILL. Reassert KILL even on the same running worker.
            with store.gate.mutex:
                if store.gate.pending and store.gate.pending["revision"] == ticket:
                    store.gate.logged = False
            store.reconcile_emergency()
            raise


def account(db, now):
    capital = peak = INITIAL
    daily = exposure = slots = loss = worst = 0
    assets = {}
    curve = [INITIAL]
    for r in db.execute("select * from realized_v3 order by at,stage,id"):
        capital += r["pnl"]
        peak = max(peak, capital)
        worst = max(worst, peak - capital)
        if r["at"] // 86400 == now // 86400:
            daily += r["pnl"]
            loss += max(0, -r["pnl"])
        curve.append(capital)
    for r in db.execute("select * from portfolio_v3 where pnl is null"):
        size = r["budget"] if r["state"] in OPEN else r["risk_cost"]
        if size:
            slots += 1
            exposure += size
            assets[r["asset"]] = assets.get(r["asset"], 0) + size
    return dict(
        cash=capital - exposure,
        capital=capital,
        pnl=capital - INITIAL,
        today=daily,
        loss=loss,
        exposure=exposure,
        slots=slots,
        assets=assets,
        dd=peak - capital,
        worst=worst,
        curve=curve[-200:],
    )


def validate(db, i, now):
    mode, c, epoch = control(db)
    require(mode == "RUN" and i.epoch == epoch, "Prática suspensa")
    require(
        not db.execute("select 1 from orders where state='UNKNOWN'").fetchone(),
        "Reconciliação pendente",
    )
    m = i.market
    require(
        m.asset in c["assets"] and i.token == m.token(i.side) and m.up != m.down,
        "Identidade inválida",
    )
    require(
        m.start <= i.created <= now < m.start + 280 and now - i.created <= 3,
        "Prazo vencido",
    )
    number(i.cap, D(".000001"), D(str(c["price"])))
    number(m.fee, 0, 1)
    x = i.budget
    require(
        type(x) is int
        and (
            (i.requested is None and x == UNIT == money(c["stake"]))
            or (type(i.requested) is int and i.requested > 0 and x >= UNIT)
        )
        and x <= money(c["per_order"]),
        "Stake inválida",
    )
    a = account(db, now)
    if i.requested is not None:
        require(
            x <= int(a["cash"] * number(c["risk_fraction"])), "Fração da banca excedida"
        )
    risk = x + a["exposure"]

    def limit(name, amount, maximum):
        require(
            amount <= maximum, f"{name} · US$ {D(amount) / UNIT} > {D(maximum) / UNIT}"
        )

    limit("Saldo disponível", x, a["cash"])
    limit("Exposição global", risk, money(c["total"]))
    limit("Limite por ativo", x + a["assets"].get(m.asset, 0), money(c["per_asset"]))
    require(a["slots"] < c["slots"], f"Sem vagas · {a['slots']}/{c['slots']}")
    limit("Limite diário", a["loss"] + risk, money(c["daily"]))
    limit("Drawdown", a["dd"] + risk, money(c["drawdown"]))
