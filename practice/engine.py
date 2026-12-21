import json
import time
import uuid
from datetime import datetime
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from .market import MAX_AGE, GAMMA, contract, book, get, array, number, require
from .evaluation import estimate
from .strategy import analyze, audit
from .ledger import event
from .risk import control
from .settlement import settle


def reason(e):
    if isinstance(e, ValueError) and not isinstance(e, json.JSONDecodeError):
        return str(e)[:100]
    return type(e).__name__ + " " + str(getattr(e, "code", ""))


def pair(m, data):
    start = time.monotonic()
    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(book, m, side) for side in ("UP", "DOWN")]
    data["pair_ms"] = round((time.monotonic() - start) * 1000)
    books = []
    errors = []
    for side, f in zip(("UP", "DOWN"), futures):
        error = f.exception()
        if error:
            errors.append(error)
            b = getattr(error, "snapshot", None)
        else:
            b = f.result()
            books.append(b)
        if b is not None:
            prefix = side.lower()
            data[prefix + "_stamp"] = b.stamp
            data[prefix + "_min"] = b.minimum
            data[prefix + "_bid"] = b.bids[0][0] if b.bids else None
            data[prefix] = b.asks[0][0] if b.asks else None
            data[prefix + "_levels"] = [len(b.bids), len(b.asks)]
    if errors:
        raise errors[0]
    return books


def reference(raw, up, now, data):
    idx = [i.upper() for i in array(raw["outcomes"])].index("UP")
    price = number(array(raw["outcomePrices"])[idx], 0, 1)
    delta = abs(price - up.mid)
    data.update(gamma=price, mid=up.mid, deviation=delta)
    age = None
    if raw.get("updatedAt"):
        stamp = datetime.fromisoformat(raw["updatedAt"].replace("Z", "+00:00"))
        require(stamp.tzinfo is not None, "Gamma sem fuso horário")
        age = round(now - stamp.timestamp(), 3)
        data["gamma_age"] = age
        require(age >= -1, "Gamma à frente do relógio local")
    # updatedAt covers metadata, not an executable quote timestamp.
    if delta <= number(".20"):
        return False
    require(
        age is not None and age > MAX_AGE,
        f"Divergência Gamma/CLOB {delta} > 0,20 · referência recente ou sem horário",
    )
    data["confirm_required"] = True
    return True


def confirm_pair(m, up, down, c, data):
    check = {}
    fresh = pair(m, check)
    now = time.time()
    audit(m, *fresh, now, c)
    data["confirmation_ms"] = check["pair_ms"]
    for previous, current in zip((up, down), fresh):
        require(current.stamp > previous.stamp, "Confirmação CLOB sem atualização")
        require(
            previous.tick == current.tick and previous.minimum == current.minimum,
            "Regras do livro mudaram",
        )
        require(
            abs(previous.mid - current.mid) <= previous.tick,
            "Confirmação CLOB variou mais de um tick",
        )
    data["confirmed"] = True


class Engine:
    def __init__(self, store):
        self.store = store
        self.session = uuid.uuid4().hex
        self.history = {}
        self.next_settle = {}
        self.last_scan = {}
        self.last_stamp = {}
        with store.tx() as db:
            now = time.time()
            db.execute("insert into sessions values(?,?,?,0)", (self.session, now, now))

    def save(self, a, data):
        with self.store.tx() as db:
            db.execute(
                "insert into decisions(at,asset,data) values(?,?,?)",
                (time.time(), a, json.dumps(data, default=str)),
            )

    def scan(self, a, mode, c, epoch):
        started = time.time()
        start = int(started // 300) * 300
        data = dict(
            signal="ABSTER",
            online=False,
            start=start,
            session=self.session,
            epoch=epoch,
        )
        oid = None
        clock = time.monotonic()
        if a in self.last_scan:
            data["period"] = round(clock - self.last_scan[a], 3)
        self.last_scan[a] = clock
        data.update(
            spread_limit=c["spread"],
            slip_limit=c["slip"],
            price_limit=c["price"],
            interval=c["interval"],
            stake=c["stake"],
        )
        try:
            raw = get(GAMMA + f"{a}-updown-5m-{start}")
            data["gamma_ms"] = round((time.monotonic() - clock) * 1000)
            m = contract(raw, a, start)
            up, down = pair(m, data)
            now = time.time()
            up.verify(m, "UP", now)
            down.verify(m, "DOWN", now)
            data.update(
                online=True,
                spread=max(up.spread, down.spread),
                volume=raw.get("volumeNum"),
                depth=sum(p * q for p, q in up.asks[:3]),
                stamp=min(up.stamp, down.stamp),
                skew=round(abs(up.stamp - down.stamp), 3),
                fee=m.fee,
                cid=m.cid,
            )
            needs_confirmation = reference(raw, up, now, data)
            key = (m.cid, epoch)
            old, history = self.history.get(a, (None, []))
            if old != key:
                data["reset"] = "Novo contrato, sessão ou configuração"
                history = []
            elif history and now - history[-1][0] > max(20, 2 * c["interval"]):
                data["reset"] = "Lacuna na coleta"
                history = []
            elif history:
                require(
                    up.stamp > self.last_stamp[a], "Snapshot UP repetido ou anterior"
                )
            history = [(ts, p) for ts, p in history if 0 < now - ts <= 60]
            data["history"] = len(history)
            intent, info = analyze(m, up, down, history, now, c, epoch)
            self.history[a] = (key, (history + [(now, up.mid)])[-30:])
            self.last_stamp[a] = up.stamp
            data.update(info)
            if intent and mode == "RUN":
                chosen = up if intent.side == "UP" else down
                with self.store.tx(False) as db:
                    require(
                        not db.execute(
                            "select 1 from orders where cid=?", (m.cid,)
                        ).fetchone(),
                        "Rodada já processada",
                    )
                    research = estimate(db, a, intent.side, intent.cap, m.fee, now)
                    data.update(research)
                    if "lower_edge" in research:
                        require(
                            research["stable"] and research["lower_edge"] > 0,
                            "Margem incerta ou insuficiente",
                        )
                    else:
                        data["exploratory"] = True
                from .strategy import check_intent

                if needs_confirmation:
                    confirm_pair(m, up, down, c, data)
                check_intent(intent, m, up, down, history, time.time(), c)
                oid = self.store.reserve(intent, evidence=data)
                data["order"] = oid
                if self.store.ack(oid):
                    time.sleep(0.25)
                    # Fresh depth after latency. No retries of financial intents.
                    latest = book(m, intent.side)
                    data.update(
                        second_ask=latest.asks[0][0], second_spread=latest.spread
                    )
                    require(
                        latest.tick == chosen.tick and latest.minimum == chosen.minimum,
                        "Regras do livro mudaram",
                    )
                    require(latest.stamp >= chosen.stamp, "Livro de execução regrediu")
                    require(
                        latest.spread <= number(c["spread"]),
                        f"Spread mudou · {latest.spread} > {c['spread']}",
                    )
                    data["reason"] = self.store.match(oid, latest)
                    if data["reason"] == "REJECTED":
                        with self.store.tx(False) as db:
                            diag = db.execute(
                                "select data from diagnostics where id=?", (oid,)
                            ).fetchone()
                            data["reason"] = json.loads(diag[0])["reason"]
                else:
                    data["reason"] = "Cancelada"
            elif mode != "RUN":
                data["reason"] = mode + " · " + info["reason"]
        except sqlite3.DatabaseError:
            raise
        except Exception as e:
            if oid:
                self.store.cancel(oid, reason(e))
            data["reason"] = reason(e)
            if not data.get("policy") or not isinstance(e, ValueError):
                data["online"] = False
                data["signal"] = "ABSTER"
            # Never append invalid quotes. Valid observations age out naturally.
        data["ms"] = round((time.monotonic() - clock) * 1000)
        self.save(a, data)

    def resolve(self, oid):
        try:
            if settle(self.store, oid, time.time()):
                self.next_settle.pop(oid, None)
        except sqlite3.DatabaseError:
            raise
        except Exception as e:
            with self.store.tx() as db:
                event(db, "RESOLUTION_WAIT", reason(e))

    def cycle(self):
        now = time.time()
        with self.store.tx(False) as db:
            mode, c, epoch = control(db)
            due = [
                r[0]
                for r in db.execute(
                    "select id from positions where qty>0 and pnl is null and start+300<=?",
                    (now,),
                )
                if self.next_settle.get(r[0], 0) <= now
            ]
        with ThreadPoolExecutor(8) as pool:
            tasks = []
            for oid in due[:8]:
                self.next_settle[oid] = now + 30
                tasks.append(pool.submit(self.resolve, oid))
            if mode in ("RUN", "PAUSE"):
                for a in c["assets"]:
                    tasks.append(pool.submit(self.scan, a, mode, c, epoch))
            for task in tasks:
                task.result()
        with self.store.tx() as db:
            # Retain financial history and signal evidence, bound periodic telemetry.
            db.execute("""delete from decisions where id<(select max(id)-50000 from decisions)
                and data like '%"signal": "ABSTER"%'""")
            db.execute(
                "update sessions set heartbeat=?,latency=? where id=?",
                (time.time(), time.time() - now, self.session),
            )
        return c["interval"] if mode in ("RUN", "PAUSE") else 2

    def loop(self, wake, done):
        while not done.is_set():
            try:
                t0 = time.monotonic()
                delay = self.cycle()
                delay = max(0.5, delay - (time.monotonic() - t0))
            except Exception as e:
                with self.store.tx() as db:
                    db.execute("update control set mode='KILL',epoch=epoch+1")
                    event(db, "FAIL_SAFE", reason(e))
                return
            wake.wait(delay)
            wake.clear()
