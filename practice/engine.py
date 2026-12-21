import json
import time
import uuid
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from .market import GAMMA, contract, book, get, array, number, require
from .evaluation import estimate
from .strategy import analyze
from .ledger import event
from .risk import control
from .settlement import settle


def reason(e):
    if isinstance(e, ValueError) and not isinstance(e, json.JSONDecodeError):
        return str(e)[:100]
    return type(e).__name__ + " " + str(getattr(e, "code", ""))


class Engine:
    def __init__(self, store):
        self.store = store
        self.session = uuid.uuid4().hex
        self.history = {}
        self.next_settle = {}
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
        try:
            raw = get(GAMMA + f"{a}-updown-5m-{start}")
            m = contract(raw, a, start)
            up, down = book(m, "UP"), book(m, "DOWN")
            now = time.time()
            up.verify(m, "UP", now)
            down.verify(m, "DOWN", now)
            idx = [i.upper() for i in array(raw["outcomes"])].index("UP")
            gamma_price = number(array(raw["outcomePrices"])[idx], 0, 1)
            data.update(
                online=True,
                up=up.asks[0][0],
                down=down.asks[0][0],
                spread=max(up.spread, down.spread),
                volume=raw.get("volumeNum"),
                depth=sum(p * q for p, q in up.asks[:3]),
                stamp=min(up.stamp, down.stamp),
                deviation=abs(gamma_price - up.mid),
                fee=m.fee,
                cid=m.cid,
            )
            require(data["deviation"] <= number(".20"), "Divergência Gamma/CLOB")
            key = (m.cid, epoch)
            old, history = self.history.get(a, (None, []))
            if old != key or (
                history and now - history[-1][0] > max(20, 2 * c["interval"])
            ):
                history = []
            intent, info = analyze(m, up, down, history, now, c, epoch)
            self.history[a] = (key, (history + [(now, up.mid)])[-30:])
            data.update(info)
            if intent and mode == "RUN":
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

                check_intent(intent, m, up, down, history, now, c)
                oid = self.store.reserve(intent, evidence=data)
                data["order"] = oid
                if self.store.ack(oid):
                    time.sleep(0.25)
                    # Fresh depth after latency. No retries of financial intents.
                    latest = book(m, intent.side)
                    require(latest.spread <= number(c["spread"]), "Spread mudou")
                    data["reason"] = self.store.match(oid, latest)
                else:
                    data["reason"] = "Cancelada"
            elif mode != "RUN":
                data["reason"] = mode + " · " + info["reason"]
        except sqlite3.DatabaseError:
            raise
        except Exception as e:
            if oid:
                self.store.cancel(oid)
            data["reason"] = reason(e)
            if not isinstance(e, ValueError) or not data.get("policy"):
                self.history.pop(a, None)
            if not isinstance(e, ValueError):
                data["online"] = False
        data["ms"] = round((time.time() - started) * 1000)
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
                delay = self.cycle()
            except Exception as e:
                with self.store.tx() as db:
                    db.execute("update control set mode='KILL',epoch=epoch+1")
                    event(db, "FAIL_SAFE", reason(e))
                return
            wake.wait(delay)
            wake.clear()
