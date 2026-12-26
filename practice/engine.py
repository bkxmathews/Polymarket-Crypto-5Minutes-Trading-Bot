import json
from contextlib import nullcontext
import time
from time import monotonic_ns
import uuid
from datetime import datetime
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from .market import MAX_AGE, GAMMA, contract, book, get, array, number, require
from . import adaptive, charts, forensic, transactions
from .strategy import analyze, audit
from .ledger import event, decode
from . import quant, underlying, exits
from .market import CLOB, winner
from .telemetry import stage
from .risk import control, account
from .settlement import settle


def reason(e):
    if isinstance(e, ValueError) and not isinstance(e, json.JSONDecodeError):
        return str(e)[:100]
    return type(e).__name__ + " " + str(getattr(e, "code", ""))


def pair(m, data, executor=None):
    start = time.monotonic()
    with nullcontext(executor) if executor else ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(book, m, side) for side in ("UP", "DOWN")]
    for f in futures:
        f.exception()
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


def confirm_pair(m, up, down, c, data, executor=None):
    check = {}
    fresh = pair(m, check, executor)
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
        self.pulse = None
        from .lab import Lab

        self.lab = Lab(store)
        self.store = store
        self.session = uuid.uuid4().hex
        self.history = {}
        self.background = False
        self.iteration = 0
        self.stopping = None
        self.workers = self.books = None
        self.next_settle = {}
        self.next_label = {}
        self.label_check = 0
        self.maintenance = 0
        self.next_reference = {}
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
        sample = None
        market_state = "ONLINE"
        if self.pulse:
            self.pulse.beat("market:" + a, "FETCHING")
        clock = time.monotonic()
        if a in self.last_scan:
            data["period"] = round(clock - self.last_scan[a], 3)
        self.last_scan[a] = clock
        data.update(
            spread_limit=c["spread"],
            slip_limit=c["slip"],
            price_limit=c["price"],
            interval=c["interval"],
            legacy_stake=c["stake"],
        )
        try:
            with stage(data, 1, dict(asset=a, start=start)) as log:
                raw = get(GAMMA + f"{a}-updown-5m-{start}")
                data["gamma_ms"] = round((time.monotonic() - clock) * 1000)
                m = contract(raw, a, start)
                up, down = pair(m, data, self.books)
                now = time.time()
                feed = self.lab.hub.snapshot(a, now)
                if raw.get("orderMinSize") is not None:
                    require(
                        up.minimum == down.minimum == number(raw["orderMinSize"]),
                        "Mínimos Gamma/CLOB divergentes",
                    )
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
                log.update(
                    decision="OK",
                    cid=m.cid,
                    age=round(now - data["stamp"], 3),
                    levels=[data["up_levels"], data["down_levels"]],
                )
            acquisition_ms = round((time.monotonic() - clock) * 1000)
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
            with stage(data, 2, dict(history=len(history), mid=up.mid)) as log:
                legacy = dict(c, price=min(number(c["price"]), number(".65")))
                _, info = analyze(m, up, down, history, now, legacy, epoch)
                feat = quant.features(m, up, down, history, now)
                log.update(
                    decision=info["signal"], reason=info["reason"], features=feat
                )
            self.history[a] = (key, (history + [(now, up.mid)])[-30:])
            self.last_stamp[a] = up.stamp
            data.update(
                {
                    k: v
                    for k, v in info.items()
                    if k
                    in ("pressure", "volatility", "momentum", "history", "required")
                }
            )
            data["legacy"] = info
            with stage(data, 3, dict(up=up.mid, down=down.mid)) as log:
                with self.store.tx(False) as db:
                    p = quant.predict(db, m, up, down, now)
                    pos = exits.position(db, m.cid)
                    fresh_horizon = (
                        feat["observations"] >= 4
                        and not db.execute(
                            "select 1 from forecasts where cid=? and horizon=? and version=?",
                            (m.cid, p["horizon"], quant.VERSION),
                        ).fetchone()
                    )
                log.update(decision="PREVISÃO", forecast=p)
            with stage(
                data, 4, dict(asks=[data["up"], data["down"]], fee=m.fee)
            ) as log:
                offers = {
                    side: quant.opportunity(m, b, side, p, c)
                    for side, b in [("UP", up), ("DOWN", down)]
                }
                log.update(decision="SHADOW", offers=offers)
            with stage(data, 5, dict(cid=m.cid, version=p["version"])) as log:
                shadow = quant.review(m, up, down, now, c, p, offers)
                log.update(
                    decision=shadow, reason=[o["reason"] for o in offers.values()]
                )
            data["shadow"] = shadow
            with stage(data, 8, dict(horizon=p["horizon"])) as log:
                recorded = False
                if fresh_horizon:
                    with self.store.tx() as db:
                        recorded = quant.record(
                            db,
                            m,
                            p,
                            dict(
                                forecast=p,
                                features=feat,
                                offers=offers,
                                shadow=shadow,
                                legacy=info["signal"],
                                mode=mode,
                            ),
                        )
                log.update(
                    decision="REGISTRADA"
                    if recorded
                    else ("AQUECIMENTO" if feat["observations"] < 4 else "JÁ AMOSTRADA")
                )
            sample = (
                m,
                up,
                down,
                now,
                c,
                epoch,
                feat,
                p,
                info["signal"],
                shadow,
                recorded,
                raw.get("volumeNum"),
                raw.get("eventMetadata", {}).get("priceToBeat")
                if isinstance(raw.get("eventMetadata"), dict)
                else None,
                acquisition_ms,
            )
            tape = self.lab.tapes.get(a)
            spot = charts.underlying(
                tape.snapshot(now, sample[-2]) if tape and tape.m == m else {}, now
            )

            def select(db, at):
                return adaptive.choose(
                    db,
                    m,
                    up,
                    down,
                    p,
                    feat,
                    c,
                    epoch,
                    at,
                    account(db, at),
                    round((time.monotonic() - clock) * 1000),
                    spot,
                )

            intent = None
            if recorded and mode in ("RUN", "PAUSE") and needs_confirmation:
                confirm_pair(m, up, down, c, data, self.books)
            if recorded and not pos and mode == "RUN":
                with stage(data, 6, dict(policy=adaptive.VERSION, mode=mode)) as log:
                    with self.store.tx(False) as db:
                        intent, decision = select(db, now)
                    data.update(decision)
                    log.update(decision=decision["signal"], reason=decision["reason"])
            else:
                data.update(
                    policy=adaptive.VERSION,
                    spot=spot,
                    reason="Posição aberta" if pos else "Aguardar novo horizonte",
                )
            data["calibration"] = {
                k: p.get(k)
                for k in (
                    "prior",
                    "up",
                    "low",
                    "high",
                    "train",
                    "validation",
                    "model_brier",
                    "market_brier",
                    "beats_market",
                )
            }
            if not recorded:
                intent = None
                data.update(
                    signal="ABSTER",
                    reason=info["reason"]
                    if feat["observations"] < 4
                    else "Aguardar novo horizonte",
                )
            if pos and mode == "RUN":
                data["signal"] = "MANTER"
                original = up if pos["side"] == "UP" else down
                with stage(
                    data, 6, dict(position=pos["id"], enabled=c["adaptive_exit"])
                ) as log:
                    proposal = exits.plan(pos, m, original, p, feat, c, now)
                    data["reason"] = (
                        proposal["reason"]
                        if c["adaptive_exit"]
                        else "Posição aberta · saída desativada"
                    )
                    log.update(
                        decision=proposal["decision"]
                        if c["adaptive_exit"]
                        else "MANTER",
                        proposal=proposal,
                    )
                if c["adaptive_exit"] and proposal["decision"] == "VENDER":
                    with stage(data, 7, dict(sale=pos["id"])) as log:
                        if needs_confirmation and not data.get("confirmed"):
                            confirm_pair(m, up, down, c, data, self.books)
                        time.sleep(0.25)
                        latest = book(m, pos["side"])
                        receipt = exits.execute(
                            self.store, m, latest, p, feat, epoch, proposal, original
                        )
                        data["reason"] = (
                            "Venda simulada · " + str(receipt["sold"] / 1e6) + " cotas"
                        )
                        log.update(decision="VENDA", receipt=receipt)
            elif intent and mode == "RUN":
                data.update(
                    entry_probability=p[intent.side.lower()],
                    entry_model=p["version"],
                    entry_validated=p["validated"],
                )
                with stage(
                    data,
                    6,
                    dict(side=intent.side, budget=intent.budget, cap=intent.cap),
                ) as log:
                    chosen = up if intent.side == "UP" else down
                    with self.store.tx(False) as db:
                        require(
                            not db.execute(
                                "select 1 from orders where cid=?", (m.cid,)
                            ).fetchone(),
                            "Rodada já processada",
                        )
                    oid = self.store.reserve(
                        intent, evidence=data, review=lambda db, at: select(db, at)[0]
                    )
                    data["order"] = oid
                    log.update(decision="RESERVA", order=oid)
                with stage(data, 7, dict(order=oid)) as log:
                    if self.store.ack(oid):
                        time.sleep(0.25)
                        # Fresh depth after latency. No retries of financial intents.
                        latest = book(m, intent.side)
                        data.update(
                            second_ask=latest.asks[0][0], second_spread=latest.spread
                        )
                        require(
                            latest.tick == chosen.tick
                            and latest.minimum == chosen.minimum,
                            "Regras do livro mudaram",
                        )
                        require(
                            latest.stamp >= chosen.stamp, "Livro de execução regrediu"
                        )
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
                    log.update(decision=data["reason"])
            elif mode != "RUN":
                data["reason"] = mode + " · " + data["reason"]
        except sqlite3.Error:
            raise
        except Exception as e:
            if getattr(e, "code", None) == 404 or str(e) == "Mercado fechado":
                market_state = "NO_MARKET"
            elif isinstance(e, OSError):
                market_state = "EXTERNAL_ERROR"
            elif isinstance(e, (ValueError, KeyError)):
                market_state = "VETO" if data.get("online") else "INVALID_DATA"
            else:
                market_state = "INTERNAL_ERROR"
            data["signal"] = "ABSTER"
            if oid:
                self.store.cancel(oid, reason(e))
            data["reason"] = reason(e)
            if not data.get("policy") or not isinstance(e, ValueError):
                data["online"] = False
                data["signal"] = "ABSTER"
            # Never append invalid quotes. Valid observations age out naturally.
        data["ms"] = round((time.monotonic() - clock) * 1000)
        self.save(a, data)
        if self.pulse:
            self.pulse.beat("market:" + a, market_state)
        if sample:
            if self.pulse:
                self.pulse.beat("lab:" + a, "PROCESSING")
            try:
                self.lab.process(
                    *sample, not needs_confirmation or bool(data.get("confirmed"))
                )
                if self.pulse:
                    self.pulse.beat("lab:" + a, "COMPLETED")
            except sqlite3.Error:
                raise  # an unresolved storage failure is not a strategy veto
            except Exception as exc:
                self.store.audit.emit("veto", error=exc, phase="LAB_VETO")
                if self.pulse:
                    self.pulse.beat(
                        "lab:" + a, "VETO" if isinstance(exc, ValueError) else "ERROR"
                    )
                with self.store.tx() as db:
                    event(db, "LAB_VETO", a + " " + forensic.error_type(exc))

            try:
                self.lab.challenge(
                    m,
                    up,
                    down,
                    now,
                    c,
                    epoch,
                    feat,
                    p,
                    recorded,
                    feed,
                    not needs_confirmation or bool(data.get("confirmed")),
                    clock,
                )
            except sqlite3.Error:
                raise
            except Exception as exc:
                self.store.audit.emit("veto", error=exc, phase="F6_VETO")
                with self.store.tx() as db:
                    event(db, "F6_VETO", a + " " + forensic.error_type(exc))

    def resolve(self, oid):
        try:
            if settle(self.store, oid, time.time()):
                self.next_settle.pop(oid, None)
        except sqlite3.Error:
            raise
        except Exception as e:
            with self.store.tx() as db:
                event(db, "RESOLUTION_WAIT", reason(e))

    def observe(self, asset, start):
        trace = {}
        try:
            with stage(trace, 1, dict(asset=asset, start=start - 300)) as log:
                try:
                    value = underlying.previous(asset, start)
                except (ValueError, KeyError):
                    log["fallback"] = "Janela anterior indisponível"
                    value = underlying.previous(asset, start - 300)
                log.update(decision="REFERÊNCIA", value=value)
                self.next_reference[asset] = start + 300
        except Exception:
            pass  # stage recorded the failure, reference is never an input to execution
        with self.store.tx() as db:
            event(db, "UNDERLYING", json.dumps(trace, default=str))

    def label(self, m):
        trace = {}
        try:
            with stage(trace, 8, dict(cid=m.cid)) as log:
                raw = get(CLOB + "markets/" + m.cid)
                observed = time.time()
                side = winner(m, raw, observed)
                log.update(decision=side or "PENDENTE")
                if side:
                    with self.store.tx() as db:
                        db.execute(
                            "insert or ignore into outcomes values(?,?,?,?)",
                            (m.cid, side, observed, "CLOB.closed.tokens.winner"),
                        )
                    self.next_label.pop(m.cid, None)
        except sqlite3.Error:
            raise
        except Exception:
            pass  # retry after cooldown
        with self.store.tx() as db:
            event(db, "SHADOW_RESULT", json.dumps(trace))

    def _task(self, cycle, index, submitted, fn, args):
        started = monotonic_ns()
        token = forensic.TASK.set((cycle, index, "worker", self.stopping))
        try:
            return fn(*args)
        except transactions.Cancelled:
            raise
        except Exception as exc:
            # Capture on the producer, even if a previous Future is still busy.
            observed = forensic.observation(self.store.audit)
            if self.background:
                self.store.gate.trip(
                    "Falha do motor · " + forensic.error_type(exc), "FAIL_SAFE"
                )
            self.store.audit.emit(
                "task_error",
                error=exc,
                critical=True,
                incident=forensic.tag(self.store.gate.status()["incident"]),
                submitted_ns=submitted,
                started_ns=started,
                **observed,
            )
            raise
        finally:
            forensic.TASK.reset(token)

    def cycle(self):
        self.store.gate.inspect()
        self.store.reconcile_emergency()
        now = time.time()
        with self.store.tx(False) as db:
            mode, c, epoch = control(db)
            self.store.audit.last_mode = (
                mode if mode in ("PAUSE", "RUN", "STOP", "KILL") else "unknown"
            )
            due = [
                r[0]
                for r in db.execute(
                    "select id from positions where qty>0 and pnl is null and start+300<=?",
                    (now,),
                )
                if self.next_settle.get(r[0], 0) <= now
            ]
            labels = []
            if mode in ("RUN", "PAUSE") and now >= self.label_check:
                self.label_check = now + 15
                seen = set()
                for r in db.execute(
                    """select f.cid,f.market from forecasts f left join outcomes o using(cid)
                    where f.start<=? and o.cid is null order by f.start desc""",
                    (now - 300,),
                ):
                    if r["cid"] in seen:
                        continue
                    seen.add(r["cid"])
                    if self.next_label.get(r["cid"], 0) <= now:
                        labels.append(decode(r))
                    if len(labels) >= 4:
                        break
        if self.background:
            self.lab.hub.configure(c["assets"] if mode in ("RUN", "PAUSE") else ())
        self.lab.cancel_streams(c["assets"] if mode in ("RUN", "PAUSE") else ())
        with (
            nullcontext(self.workers) if self.workers else ThreadPoolExecutor(6)
        ) as pool:
            tasks = []

            def submit(fn, *args):
                tasks.append(
                    pool.submit(
                        self._task,
                        self.iteration,
                        len(tasks) + 1,
                        monotonic_ns(),
                        fn,
                        args,
                    )
                )

            for oid in due[:8]:
                self.next_settle[oid] = now + 30
                submit(self.resolve, oid)
            if mode in ("RUN", "PAUSE"):
                for a in c["assets"]:
                    submit(self.scan, a, mode, c, epoch)
                for m in labels:
                    self.next_label[m.cid] = now + 60
                    submit(self.label, m)
                for a in c["assets"]:
                    if self.next_reference.get(a, 0) <= now:
                        self.next_reference[a] = now + 30
                        submit(self.observe, a, int(now // 300) * 300)
            cancelled = False
            for task in tasks:
                try:
                    task.result()
                except transactions.Cancelled:
                    # Don't let a cancelled waiter hide a producer's real fault.
                    cancelled = True
                except Exception as exc:
                    self.store.audit.emit(
                        "future_error",
                        error=exc,
                        submitted=len(tasks),
                        running=sum(f.running() for f in tasks),
                        finished=sum(f.done() for f in tasks),
                        cancelled=sum(f.cancelled() for f in tasks),
                    )
                    raise
            if cancelled:
                raise transactions.Cancelled()
        with self.store.tx() as db:
            # Retain financial history and signal evidence, bound periodic telemetry.
            from .paper import sweep

            sweep(db, time.time())
            if now >= self.maintenance:
                self.maintenance = now + 300
                db.execute("""delete from decisions where id<(select max(id)-50000 from decisions)
                and data like '%"signal": "ABSTER"%'""")
            db.execute(
                "update sessions set heartbeat=?,latency=? where id=?",
                (time.time(), time.time() - now, self.session),
            )
        if self.pulse:
            self.pulse.cycle(mode)
        return c["interval"] if mode in ("RUN", "PAUSE") else 2

    def loop(self, wake, done):
        try:
            self.background = True
            # Separate bounded pools prevent workers waiting for work on their own pool.
            self.workers = ThreadPoolExecutor(6, thread_name_prefix="cycle")
            self.books = ThreadPoolExecutor(6, thread_name_prefix="book")
            self._loop(wake, done)
        finally:
            for name, pool in (("cycles", self.workers), ("books", self.books)):
                self.shutdown_step = name
                if pool:
                    pool.shutdown(wait=True, cancel_futures=True)
            self.shutdown_step = "hub"
            self.lab.hub.configure(())
            self.shutdown_step = "router"
            self.lab.cancel_streams()
            if hasattr(self.lab.connect, "stop"):
                self.shutdown_step = "broker"
                self.lab.connect.stop()
            self.shutdown_step = "refresh"
            self.lab.stop_refresh()
            self.shutdown_step = "done"

    def _transports(self):
        # Copy the small registry without entering any socket or broker lock.
        # Never include a URL, IPC data or an authentication capability.
        try:
            channels = getattr(self.lab.connect, "sessions", {}).copy()
            return [
                dict(pid=c.process.pid, rc=c.process.returncode)
                for c in channels.values()
            ]
        except Exception:
            return None

    def _loop(self, wake, done):
        self.stopping = done
        while not done.is_set():
            self.iteration += 1
            token = forensic.TASK.set((self.iteration, 0, "engine", done))
            try:
                t0 = time.monotonic()
                delay = self.cycle()
                delay = max(0.5, delay - (time.monotonic() - t0))
            except Exception as e:
                if isinstance(e, transactions.Cancelled) and (
                    done.is_set() or self.store.gate.status()["blocked"]
                ):
                    if done.wait(0.25):
                        return
                    continue
                observed = forensic.observation(self.store.audit)
                origin = "Falha do motor · " + forensic.error_type(e)
                try:
                    state = self.store.stop_admissions(origin, "FAIL_SAFE")
                except Exception as secondary:
                    # Keep the original error even on a reconciliation failure.
                    self.store.gate.trip(origin, "FAIL_SAFE")
                    state = self.store.gate.status()
                    self.store.audit.emit(
                        "reconcile_error", error=secondary, critical=True
                    )
                incident = forensic.tag(state["incident"])
                self.store.audit.emit(
                    "engine_error",
                    error=e,
                    critical=True,
                    incident=incident,
                    transports=self._transports(),
                    **observed,
                    blocked=state["blocked"],
                    persisted=state["persisted"],
                )
                try:
                    attempts = 1
                    while (
                        attempts <= 10 and not state["recorded"] and not done.wait(0.02)
                    ):
                        state = self.store.reconcile_emergency()
                        attempts += 1
                    self.store.audit.emit(
                        "reconcile",
                        incident=incident,
                        recorded=state["recorded"],
                        attempts=attempts,
                    )
                except Exception as secondary:
                    self.store.audit.emit(
                        "reconcile_error",
                        error=secondary,
                        critical=True,
                        incident=incident,
                    )
                return
            finally:
                forensic.TASK.reset(token)
            wake.wait(delay)
            wake.clear()
