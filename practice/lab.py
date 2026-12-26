"""Event consumer for shadow research. Isolated from the practice execution path."""

from contextlib import contextmanager
from decimal import Decimal as D
import threading
import time

from . import (
    forensic,
    feeds,
    adaptive,
    paper,
    capital,
    learning,
    charts,
    stream,
    underlying,
)
from .market import book, require
from .risk import control
from .strategy import audit


class Lab:
    def __init__(self, store):
        self.store = store
        self.pulse = None
        self.models = {}
        self.series = {}
        self.tapes = {}
        self.connect = stream.optional_connector()
        self.router = stream.Router(self.connect)
        self.hub = feeds.Hub(self.connect)
        self.hub.router = self.router
        self.fitted = {}
        self.tape_lock = threading.RLock()
        self.refresh_idle = threading.Condition()
        self.refresh_closing = False
        self.refresh_active = 0

    @contextmanager
    def refresh_tx(self, write=True):
        # A daemon can still return from HTTP after its tape was discarded.
        # Only account for DB work. Never hold this gate over network I/O.
        with self.refresh_idle:
            if self.refresh_closing:
                raise RuntimeError("Refresh encerrado")
            self.refresh_active += 1
        token = forensic.TASK.set((None, None, "refresh", None))
        try:
            with self.store.tx(write) as db:
                yield db
        finally:
            forensic.TASK.reset(token)
            with self.refresh_idle:
                self.refresh_active -= 1
                self.refresh_idle.notify_all()

    def stop_refresh(self):
        with self.refresh_idle:
            self.refresh_closing = True
            if not self.refresh_idle.wait_for(
                lambda: self.refresh_active == 0, timeout=5
            ):
                raise TimeoutError("Refresh ativo")

    def cancel_streams(self, assets=()):
        for asset in list(self.tapes):
            if asset not in assets:
                self.tapes.pop(asset).closed.set()

        self.router.update(list(self.tapes.values()))

    def feed(self, m):
        with self.tape_lock:
            return self._feed(m)

    def _feed(self, m):
        tape = self.tapes.get(m.asset)
        if not tape or tape.m != m:
            if tape:
                tape.closed.set()
            tape = self.tapes[m.asset] = stream.Tape(m)
            if self.connect:
                self.router.update(list(self.tapes.values()))
                threading.Thread(target=self.refresh, args=(tape,), daemon=True).start()
        return tape

    def refresh(self, tape):
        """Coalesce notifications. Re-read both HTTP books, never patch stale levels."""
        m = tape.m
        try:
            reference = underlying.live_reference(m)
            with tape.lock:
                tape.reference = (reference, time.time())
        except Exception as exc:
            with tape.lock:
                tape.errors["reference"] = type(exc).__name__
        while not tape.closed.is_set() and time.time() < m.start + 280:
            if not tape.wake.wait(1):
                continue
            tape.wake.clear()
            if self.pulse:
                self.pulse.beat("refresh:" + m.asset, "PROCESSING")
            try:
                with self.refresh_tx(False) as db:
                    mode, c, epoch = control(db)
                    needed = db.execute(
                        """select 1 from lab_orders where cid=? and (state='PENDING'
                      or (exit_plan is not null and sale_receipt is null and sold=0))""",
                        (m.cid,),
                    ).fetchone()
                    probe = db.execute(
                        "select 1 from lab_trials where cid=? and observed is null",
                        (m.cid,),
                    ).fetchone()
                if (needed and mode == "RUN") or (probe and mode in ("RUN", "PAUSE")):
                    books = {s: book(m, s) for s in ("UP", "DOWN")}
                    with self.refresh_tx() as db:
                        if not tape.closed.is_set() and control(db) == (mode, c, epoch):
                            paper.advance(db, m, books, c, epoch, time.time())
                if self.pulse:
                    self.pulse.beat("refresh:" + m.asset, "COMPLETED")
            except Exception as exc:
                if self.pulse:
                    self.pulse.beat(
                        "refresh:" + m.asset,
                        "EXTERNAL_ERROR" if isinstance(exc, OSError) else "ERROR",
                    )
                with tape.lock:
                    tape.errors["refresh"] = type(exc).__name__
            tape.closed.wait(1)

    def process(
        self,
        m,
        up,
        down,
        now,
        settings,
        epoch,
        feat,
        baseline,
        v2,
        f3,
        recorded,
        volume,
        reference,
        latency,
        confirmed,
    ):
        audit(m, up, down, now, settings)
        a = m.asset
        h = baseline["horizon"]
        key = (m.cid, h)
        books = {"UP": up, "DOWN": down}
        prev, series = self.series.get(a, (None, []))
        if prev != (m.cid, epoch) or (
            series and now - series[-1][0] > max(20, 2 * settings["interval"])
        ):
            series = []
        if series and now <= series[-1][0]:
            return
        series.append((now, up.mid))
        self.series[a] = ((m.cid, epoch), series)
        tape = self.feed(m).snapshot(now, reference)
        if not recorded:
            # Cycle-end sweep still expires stale probes. No writer for an idle book.
            with self.store.tx(False) as db:
                pending = db.execute(
                    "select 1 from lab_trials where cid=? and observed is null limit 1",
                    (m.cid,),
                ).fetchone()
                orders = db.execute(
                    "select 1 from lab_orders where cid=? limit 1", (m.cid,)
                ).fetchone()
            if not pending and not orders:
                return
        chart = charts.analyze(series, now, feat, tape)
        prior = baseline["prior"]
        x = learning.vector(feat, chart, prior)
        cached, model = self.models.get(a, (None, None))
        if cached != key:
            with self.store.tx(False) as db:
                past, val = learning.history(db, m, h, now)
            model = learning.fit(past, val)
            self.models[a] = (key, model)
        p = learning.predict(model, x, prior)
        data = dict(
            prediction=p,
            chart=chart,
            volume_gamma=volume,
            features=feat,
            phase3=baseline["up"],
            prior=prior,
            latency_ms=latency,
            errors=tape.get("errors", {}),
            signals=dict(v2_signal=v2, phase3_signal=f3, adaptive="ABSTER"),
            arb=capital.pair_cost(m, up, down, settings),
            offers={},
            decisions={},
        )
        with self.store.tx() as db:
            mode, c, current = control(db)
            if current != epoch or c != settings or mode not in ("RUN", "PAUSE"):
                return
            clock = time.time()
            require(0 <= clock - now <= 3, "Análise tardia")
            audit(m, up, down, clock, c)
            data["mode"] = mode
            latency += round(1000 * (clock - now))
            data["decision_ms"] = latency
            if confirmed:
                paper.advance(db, m, books, c, epoch, clock)
                if mode == "RUN":
                    data["position"] = paper.monitor(
                        db, m, books, p, feat, c, epoch, clock
                    )
                    if c["adaptive_exit"] and "validated" in baseline:
                        data["exit5"] = paper.monitor(
                            db,
                            m,
                            books,
                            dict(
                                baseline,
                                ready=baseline["validated"]
                                and baseline.get("beats_market"),
                            ),
                            feat,
                            c,
                            epoch,
                            clock,
                            "phase5",
                        )
            if not recorded:
                return
            paper.probes(db, m, h, books, c, clock)
            if "validated" in baseline:
                spot = chart["underlying"]
                candidate, info = adaptive.choose(
                    db,
                    m,
                    up,
                    down,
                    baseline,
                    feat,
                    c,
                    epoch,
                    clock,
                    capital.balance(db, "phase5", clock),
                    latency,
                    spot,
                )
                data["phase5"] = info
                answer = info["reason"] if not candidate else "Pausa ou sem confirmação"
                if candidate and mode == "RUN" and confirmed:
                    answer = paper.propose(
                        db,
                        m,
                        books,
                        c,
                        epoch,
                        clock,
                        "phase5",
                        candidate.side,
                        candidate.budget,
                        dict(
                            prediction=baseline,
                            features=feat,
                            latency=latency,
                            spot=spot,
                            horizon=h,
                        ),
                    )
                data["decisions"]["phase5"] = answer
            account = capital.balance(db, "adaptive", clock)
            account["correlations"] = capital.correlations(
                db, a, account["assets"], now
            )
            data["risk"] = account
            for side, b in books.items():
                cap, depth = capital.quote(b, c)
                cost = cap + m.fee * cap * (1 - cap)
                o = data["offers"][side] = dict(
                    ask=b.asks[0][0],
                    bid=b.bids[0][0],
                    stamp=b.stamp,
                    token=b.token,
                    cap=cap,
                    depth=depth,
                    minimum=b.minimum,
                    fee=m.fee,
                    break_even=cost,
                    reason=p["reason"],
                )
                if not p["ready"] or cap < b.asks[0][0]:
                    if cap < b.asks[0][0]:
                        o["reason"] = "Preço acima do teto"
                    continue
                lower = p["low"] if side == "UP" else 1 - p["high"]
                capacities = capital.fill_history(
                    db, a, side, int(b.asks[0][0] * 10), now
                )
                result = capital.size(
                    account,
                    c,
                    a,
                    cap,
                    m.fee,
                    lower,
                    p["high"] - p["low"],
                    feat["rms"],
                    depth,
                    latency,
                    capacities,
                )
                o.update(
                    size=result,
                    ev_share=p[side.lower()] - cost,
                    reason=result["reason"],
                )
                if result["amount"] and feat["remaining"] <= 32:
                    o["reason"] = "Janela insuficiente"
                if (
                    result["amount"]
                    and feat["observations"] >= 4
                    and feat["remaining"] > 32
                ):
                    require(
                        data["signals"]["adaptive"] == "ABSTER",
                        "Oportunidades conflitantes",
                    )
                    data["signals"]["adaptive"] = side
                    o["weighted_edge"] = result["fill_lower"] * o["ev_share"]
            for strategy, side in data["signals"].items():
                if side == "ABSTER":
                    answer = "ABSTER"
                elif mode != "RUN" or not confirmed or latency > 2000:
                    answer = "Pausa, confirmação ou latência"
                else:
                    offer = data["offers"][side]
                    amount = (
                        offer["size"]["amount"]
                        if strategy == "adaptive"
                        else paper.UNIT
                    )
                    answer = paper.propose(
                        db,
                        m,
                        books,
                        c,
                        epoch,
                        clock,
                        strategy,
                        side,
                        amount,
                        dict(
                            prediction=p,
                            size=offer.get("size"),
                            arm=strategy,
                            features=feat,
                            quote=offer,
                            horizon=h,
                            phase3=baseline["up"],
                            reason="Sinal " + strategy,
                        ),
                    )
                data["decisions"][strategy] = answer
            db.execute(
                "insert into lab_samples values(?,?,?,?,?,?,?,?,?)",
                (
                    m.cid,
                    a,
                    m.start,
                    h,
                    learning.VERSION,
                    now,
                    paper.dump(x),
                    str(prior),
                    paper.dump(data),
                ),
            )

    def challenge(
        self, m, up, down, at, c, epoch, feat, base, recorded, feed, confirmed, started
    ):
        """Train outside the financial writer. A missing sample never becomes a label."""
        from . import experts
        from collections import deque

        a, h = m.asset, base["horizon"]
        with self.hub.lock:
            line = self.hub.contract.get(a)
            if not line or line[-1][2] != m.cid:
                line = self.hub.contract[a] = deque(maxlen=90)
            line.append((at, float(up.mid), m.cid))
        if not recorded:
            if not c["adaptive_exit"]:
                return
            with self.store.tx(False) as db:
                if not db.execute(
                    "select 1 from lab_orders where cid=? and strategy='phase6' and qty>0 and sold=0 and exit_plan is null",
                    (m.cid,),
                ).fetchone():
                    return
        begin = time.perf_counter_ns()
        x, regime = experts.features(up, down, feat, feed)
        try:
            audit(m, up, down, at, c)
        except ValueError:
            confirmed = False
        if not confirmed or max(up.stamp, down.stamp) > at:
            x, regime = None, "unknown"
        key = (m.cid, h)
        previous, state = self.fitted.get(a, (None, None))
        if previous != key or state is None:
            with self.store.tx(False) as db:
                rows = experts.history(db, m, h, at)
            if x:
                state = experts.fit(*rows)
                self.fitted[a] = key, state
            else:
                state = dict(
                    train=len(rows[0]),
                    selection=len(rows[1]),
                    validation=len(rows[2]),
                    models={},
                )
        p = experts.predict(state, x, base["prior"], at)
        books = {"UP": up, "DOWN": down}
        report = dict(
            asset=a,
            contract=m.slug,
            epoch=epoch,
            at=at,
            horizon=h,
            regime=regime,
            prediction=p,
            quality=feed["quality"],
            source=feed.get("source"),
            clock=feed.get("clock"),
            age=feed.get("age"),
            trade=feed.get("last"),
            basis=feed.get("basis_usdt_usd"),
            latency=feed.get("latency_ms"),
            reference="CLOB.closed.tokens.winner",
            champion=base["up"],
            audit="DADOS_APROVADOS"
            if x
            else ("DADOS_INSUFICIENTES" if not feed["usable"] else "VETO"),
            trained=list(state["models"]),
            signal="ABSTER",
            reason=p["reason"],
            quote={
                k: dict(
                    ask=b.asks[0][0],
                    bid=b.bids[0][0],
                    stamp=b.stamp,
                    minimum=b.minimum,
                    spread=b.spread,
                )
                for k, b in books.items()
            },
        )
        with self.store.tx() as db:
            mode, actual, current = control(db)
            if mode not in ("RUN", "PAUSE") or actual != c or current != epoch:
                return
            now = time.time()
            latency = round((time.monotonic() - started) * 1000)
            report.update(mode=mode, latency_ms=latency)
            if (
                not confirmed
                or latency > 2000
                or not 0 <= now - at <= 3
                or max(up.stamp, down.stamp) > at
            ):
                report["audit"] = "VETO"
                report["reason"] = "Sem confirmação ou cotação tardia"
            elif p["ready"]:
                audit(m, up, down, now, c)
                if mode == "RUN" and c["adaptive_exit"]:
                    report["exit"] = paper.monitor(
                        db, m, books, p, feat, c, epoch, now, "phase6"
                    )
                if recorded:
                    spot = dict(
                        trend=D(str(x["trend"]["ret60"])), source=feed.get("source")
                    )
                    pos = capital.balance(db, "phase6", now)
                    candidate, review = adaptive.choose(
                        db,
                        m,
                        up,
                        down,
                        p,
                        feat,
                        c,
                        epoch,
                        now,
                        pos,
                        latency,
                        spot,
                        challenger=True,
                    )
                    report["audit"] = "CANDIDATO" if candidate else "SEM_ENTRADA"
                    report.update(
                        signal=review["signal"],
                        reason=review["reason"],
                        offers=review["offers"],
                    )
                    if candidate and mode == "RUN":
                        report["execution"] = paper.propose(
                            db,
                            m,
                            books,
                            c,
                            epoch,
                            now,
                            "phase6",
                            candidate.side,
                            candidate.budget,
                            dict(
                                prediction=p,
                                features=feat,
                                latency=latency,
                                spot=spot,
                                horizon=h,
                            ),
                        )
                    elif candidate:
                        report["execution"] = "PAUSE"
            report["elapsed_us"] = (time.perf_counter_ns() - begin) // 1000
            if recorded:
                db.execute(
                    "insert into specialist_samples values(?,?,?,?,?,?,?,?,?,?)",
                    (
                        m.cid,
                        a,
                        m.start,
                        h,
                        experts.VERSION,
                        at,
                        regime,
                        float(base["prior"]),
                        paper.dump(x) if x else None,
                        paper.dump(report),
                    ),
                )
        with self.hub.lock:
            self.hub.latest[a] = report
