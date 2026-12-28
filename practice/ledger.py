"""Single local simulated venue. Emergency admission is independent of the accounting writer."""

import json
import threading
from collections import deque
import sqlite3
import sys
from pathlib import Path
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from decimal import Decimal as D, ROUND_CEILING
from .market import Market, require

from . import migration, emergency, forensic, transactions, lifecycle

UNIT = 10**6
OPEN = ("RESERVED", "ACK", "UNKNOWN")
SCHEMA = """
create table if not exists emergency_guard(id integer primary key check(id=1),ticket text not null,last_stop text);
create table if not exists control(id integer primary key check(id=1),mode text,config text,epoch integer);
create table if not exists sessions(id text primary key,started real,heartbeat real,latency real);
create table if not exists decisions(id integer primary key,at real,asset text,data text);
create index if not exists decisions_at on decisions(at,asset);
create index if not exists decisions_asset on decisions(asset,id);
create table if not exists events(id integer primary key,at real,kind text,detail text);
create table if not exists orders(
 id text primary key, asset text, start integer, cid text unique, market text, side text,
 token text, budget integer check(budget>0), cap text, created real, state text,
 unique(asset,start));
create table if not exists diagnostics(id text primary key references orders, data text);
create table if not exists receipts(id text primary key references orders, payload text);
create table if not exists fills(id text references orders,level integer,price text,
 shares integer check(shares>0),cost integer check(cost>0),fee integer check(fee>=0),primary key(id,level));
create table if not exists results(id text primary key references orders,at real,winner text,pnl integer,source text);
create view if not exists positions as
 select o.*,coalesce(sum(shares),0) qty,coalesce(sum(cost+fee),0) spent,
 coalesce(sum(fee),0) fees,r.pnl,r.winner,r.at settled
 from orders o left join fills f using(id) left join results r using(id) group by o.id;
"""


@dataclass(frozen=True)
class Intent:
    market: Market
    side: str
    token: str
    budget: int
    cap: D
    created: float
    epoch: int
    requested: int | None = None


def decode(row):
    data = json.loads(row["market"])
    data["fee"] = D(data["fee"])
    return Market(**data)


def event(db, kind, detail):
    db.execute(
        "insert into events(at,kind,detail) values(?,?,?)", (time.time(), kind, detail)
    )


def row(db, oid):
    return db.execute("select * from orders where id=?", (oid,)).fetchone()


def levels(order, book):
    """Conservative IOC, spend includes fees. Round charges up to microdollars."""
    remaining = order["budget"]
    rate = decode(order).fee
    fills = []
    for p, size in book.asks:
        if p > D(order["cap"]):
            break
        per_share = p * (1 - p) * rate
        qty = min(int(size * UNIT), int(max(0, remaining - 2) / (p + per_share)))
        if not qty:
            break
        cost = int((qty * p).to_integral_value(rounding=ROUND_CEILING))
        fee = int((qty * per_share).to_integral_value(rounding=ROUND_CEILING))
        require(0 < cost + fee <= remaining, "Reserva insuficiente")
        remaining -= cost + fee
        fills.append([str(p), qty, cost, fee])
    return ["FILLED" if remaining <= 3 else "PARTIAL" if fills else "REJECTED", fills]


def preview(m, book, cap, budget):
    order = dict(market=json.dumps(asdict(m), default=str), budget=budget, cap=cap)
    return D(sum(f[1] for f in levels(order, book)[1])) / UNIT


def diagnostic(db, oid, **fields):
    old = db.execute("select data from diagnostics where id=?", (oid,)).fetchone()
    data = json.loads(old[0]) if old else {}
    data.update(fields)
    db.execute(
        "insert or replace into diagnostics values(?,?)",
        (oid, json.dumps(data, default=str)),
    )


def apply(db, oid):
    record = db.execute("select payload from receipts where id=?", (oid,)).fetchone()
    require(record is not None, "Recibo ausente")
    state, fills = json.loads(record[0])
    require(
        state in ("FILLED", "PARTIAL", "REJECTED")
        and bool(fills) == (state != "REJECTED"),
        "Recibo inválido",
    )
    require(sum(c + f for p, q, c, f in fills) <= row(db, oid)["budget"], "Excesso")
    db.executemany(
        "insert into fills values(?,?,?,?,?,?)",
        [(oid, i, *f) for i, f in enumerate(fills)],
    )
    db.execute("update orders set state=? where id=?", (state, oid))
    event(db, state, oid)


class Connection(sqlite3.Connection):
    admission = None


class Ledger:
    def __init__(self, path, *, audit=None):
        self.path = path
        self.audit = audit or forensic.Recorder(Path(path).parent)
        self.writers = transactions.Writers()
        self.monitor = None
        self.gate = emergency.shared(path)
        self.timing_lock = threading.Lock()
        self.write_ms = deque(maxlen=256)
        with self._setup() as db:
            db.execute("pragma journal_mode=WAL")
            from . import experts

            db.executescript(SCHEMA + migration.SCHEMA + experts.SCHEMA)
            from .risk import DEFAULT

            db.execute(
                "insert or ignore into control values(1,'STOP',?,0)",
                (json.dumps(DEFAULT),),
            )

        with self.tx() as db:
            self.gate.bootstrap(db)
        self.reconcile_emergency()

    @contextmanager
    def _setup(self):
        db = self.connect()
        try:
            yield db
        except BaseException:
            self._close_failed_setup(db)
            raise
        else:
            db.close()

    def _close_failed_setup(self, db):
        try:
            db.close()
        except BaseException as secondary:
            # Do not overwrite a pre-existing emergency on failed bootstrap.
            if self.monitor:
                self.gate.trip("Falha SQLite · close", "FAIL_SAFE")
            self.audit.emit(
                "cleanup_error", error=secondary, critical=True, phase="connect_close"
            )

    def connect(self, timeout=5):
        db = sqlite3.connect(
            self.path.resolve().as_uri() + "?mode=rw" if self.monitor else self.path,
            uri=bool(self.monitor),
            isolation_level=None,
            timeout=timeout,
            factory=Connection,
        )
        db.gate = self.gate
        try:
            db.row_factory = sqlite3.Row
            db.execute("pragma foreign_keys=on")
        except BaseException:
            self._close_failed_setup(db)
            raise
        return db

    def tx(self, write=True, *, timeout=5):
        site = forensic.site(sys._getframe(1))
        return transactions.Transaction(self, write, timeout, site).run()

    def transaction(self, write, timeout):
        return self.tx(write, timeout=timeout)

    def reconcile_emergency(self):
        """Try once, never queue behind the accounting writer. Retry on later ticks."""
        from .paper import interrupt

        state = self.gate.status()
        if not state["blocked"] or state["publishing"] or state["recorded"]:
            return state
        try:
            with self.tx(timeout=0) as db:
                with self.gate.mutex:
                    record = self.gate.pending
                    if not record or self.gate.publishing:
                        return state
                guard = db.execute(
                    "select ticket,last_stop from emergency_guard"
                ).fetchone()
                control = db.execute("select mode,epoch from control").fetchone()
                if not guard or not control or type(control["epoch"]) is not int:
                    return self.gate.status()
                ticket, last_stop = guard
                mode, epoch = control
                if ticket != record["id"] or mode != "KILL":
                    db.execute("update control set mode='KILL',epoch=epoch+1")
                    db.execute(
                        "update emergency_guard set ticket=?,last_stop=?",
                        (record["id"], record["id"]),
                    )
                    event(
                        db,
                        "EMERGENCY_RESTORE"
                        if last_stop == record["id"]
                        else record["kind"],
                        f"{record['origin']} · anterior {mode} · versão {epoch + 1} · {record['id']} · solicitado {record['at']}",
                    )
                db.execute(
                    "update orders set state='CANCELLED' where state in ('RESERVED','ACK')"
                )
                interrupt(db, "Emergência")
            with self.gate.mutex:
                if self.gate.pending is record:
                    self.gate.logged = True
            self.audit.emit("emergency_recorded", incident=forensic.tag(record["id"]))
        except (sqlite3.Error, OSError):
            pass  # No acknowledgement on failed BEGIN, writes or commit.
        return self.gate.status()

    def stop_admissions(self, origin, kind="KILL"):
        elapsed = self.gate.trip(origin, kind)
        state = self.gate.status()
        self.audit.emit(
            "emergency",
            incident=forensic.tag(state["incident"]),
            blocked=state["blocked"],
            persisted=state["persisted"],
            activation_ms=elapsed,
            fail_safe=kind == "FAIL_SAFE",
        )
        return dict(self.reconcile_emergency(), activation_ms=elapsed)

    def timings(self):
        from .feeds import percentiles

        with self.timing_lock:
            rows = list(self.write_ms)
        return dict(
            n=len(rows),
            wait_ms=percentiles([r[0] for r in rows]),
            hold_ms=percentiles([r[1] for r in rows]),
        )

    def reserve(self, intent, now=None, evidence=None, *, review=None):
        from .risk import validate

        with self.tx() as db:
            m = intent.market
            clock = time.time() if now is None else now
            emergency.protect(db)
            validate(db, intent, clock)
            if intent.requested is not None:
                from .adaptive import VERSION

                require(
                    evidence
                    and evidence.get("policy") == VERSION
                    and review
                    and review(db, clock) == intent,
                    "Reavaliação da reserva falhou",
                )
            oid = uuid.uuid4().hex
            db.execute(
                "insert into orders values(?,?,?,?,?,?,?,?,?,?,'RESERVED')",
                (
                    oid,
                    m.asset,
                    m.start,
                    m.cid,
                    json.dumps(asdict(m), default=str),
                    intent.side,
                    intent.token,
                    intent.budget,
                    str(intent.cap),
                    intent.created,
                ),
            )
            if evidence is not None:
                diagnostic(
                    db,
                    oid,
                    requested=intent.requested,
                    **{
                        k: evidence.get(k)
                        for k in (
                            "policy",
                            "first_ask",
                            "entry_probability",
                            "entry_model",
                            "entry_validated",
                            "eligible",
                            "liquidity_floor",
                            "minimum",
                            "planned",
                            "tick",
                            "slip_limit",
                            "price_limit",
                            "spread_limit",
                            "gamma",
                            "gamma_age",
                            "deviation",
                            "stamp",
                        )
                    },
                )
                db.execute(
                    "insert into decisions(at,asset,data) values(?,?,?)",
                    (
                        intent.created,
                        m.asset,
                        json.dumps(
                            dict(evidence, order=oid, stage="INTENT"), default=str
                        ),
                    ),
                )
            event(db, "RESERVED", oid)
            return oid

    def ack(self, oid):
        with self.tx() as db:
            if row(db, oid)["state"] != "RESERVED":
                return False
            emergency.protect(db)
            changed = db.execute(
                "update orders set state='ACK' where id=? and state='RESERVED'", (oid,)
            )
            if changed.rowcount:
                event(db, "ACK", oid)
            return bool(changed.rowcount)

    def match(self, oid, book, now=None, timeout=False):
        with self.tx() as db:
            now = time.time() if now is None else now
            order = row(db, oid)
            if order["state"] != "ACK":
                return order["state"]
            if db.execute("select mode from control").fetchone()[0] != "RUN":
                db.execute("update orders set state='CANCELLED' where id=?", (oid,))
                event(db, "CANCELLED", oid)
                return "CANCELLED"
            emergency.protect(db)
            m = decode(order)
            ask = book.asks[0][0] if book.asks else None
            cap = D(order["cap"])
            diagnostic(
                db,
                oid,
                ask=ask,
                cap=cap,
                age=round(now - book.stamp, 3),
                delay=round(now - order["created"], 3),
                quantity_available=sum(q for p, q in book.asks if p <= cap),
                spread=book.spread if ask and book.bids else None,
            )
            if now >= m.start + 300 or not 0 <= now - order["created"] <= 6:
                db.execute("update orders set state='EXPIRED' where id=?", (oid,))
                diagnostic(db, oid, reason="Janela encerrada ou atraso fora de 0–6s")
                event(db, "EXPIRED", oid)
                return "EXPIRED"
            book.verify(m, order["side"], now)
            require(book.stamp >= order["created"] - 2, "Snapshot anterior")
            diag = db.execute(
                "select data from diagnostics where id=?", (oid,)
            ).fetchone()
            prior = json.loads(diag[0]) if diag else {}
            if prior.get("requested") is not None:
                from .adaptive import fill_limit

                require(
                    order["created"] + 0.25 <= book.stamp <= now
                    and book.stamp > prior["stamp"]
                    and book.minimum == D(prior["minimum"])
                    and book.tick == D(prior["tick"])
                    and book.spread <= D(prior["spread_limit"]),
                    "Livro de execução incompatível",
                )
                receipt = fill_limit(
                    book, cap, m.fee, order["budget"], prior["requested"]
                )
            else:
                receipt = levels(order, book)
            if receipt[0] == "REJECTED":
                why = (
                    f"Ask {ask} > limite {cap} · sem vendas elegíveis"
                    if ask > cap
                    else "Orçamento insuficiente após taxa e arredondamento"
                )
                diagnostic(db, oid, reason=why)
            elif receipt[0] == "PARTIAL":
                diagnostic(
                    db,
                    oid,
                    reason="Profundidade esgotada até o preço limite · restante cancelado",
                )
            db.execute("insert into receipts values(?,?)", (oid, json.dumps(receipt)))
            if timeout:
                db.execute("update orders set state='UNKNOWN' where id=?", (oid,))
                event(db, "UNKNOWN", oid)
                return "UNKNOWN"
            apply(db, oid)
            return receipt[0]

    def cancel(self, oid, reason="Cancelamento local"):
        with self.tx() as db:
            if db.execute(
                "update orders set state='CANCELLED' where id=? and state in ('RESERVED','ACK')",
                (oid,),
            ).rowcount:
                diagnostic(db, oid, reason=reason)
                event(db, "CANCELLED", oid)

    def recover(self):
        self.gate.inspect()
        self.reconcile_emergency()
        with self.tx() as db:
            with lifecycle.interruptible_checks(db):
                require(
                    db.execute("pragma integrity_check").fetchone()[0] == "ok"
                    and not db.execute("pragma foreign_key_check").fetchone(),
                    "Banco inválido",
                )
            before = db.execute("select mode from control").fetchone()[0]
            for r in db.execute(
                "select id from orders where state='UNKNOWN'"
            ).fetchall():
                apply(db, r[0])
            # No external venue. Without a committed receipt no simulated fill exists.
            db.execute(
                "update orders set state='CANCELLED' where state in ('RESERVED','ACK')"
            )
            db.execute(
                "update control set mode='PAUSE', epoch=epoch+1 where mode='RUN'"
            )
            inconsistent = db.execute("""
                 select 1 from portfolio_v3 where spent>budget or remaining<0 or risk_cost<0
                 or (sold>0 and (state not in ('FILLED','PARTIAL') or (remaining=0)!=(risk_cost=0)))
                 or (state in ('FILLED','PARTIAL')) != (qty>0)
                 or (pnl is not null and (qty=0 or pnl!=(case when winner=side then remaining else 0 end)+proceeds-spent))
                 limit 1""").fetchone()
            require(not inconsistent, "Posição inconsistente")
            from .exits import reconcile

            reconcile(db)
            from .paper import interrupt

            interrupt(db, "Recuperação sem repetir intenções")
            after = db.execute("select mode from control").fetchone()[0]
            event(db, "RECOVERY", f"Reconciliação local concluída · {before} → {after}")
