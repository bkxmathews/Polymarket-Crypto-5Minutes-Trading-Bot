"""Single-user HTTPS dashboard, separate worker and emergency control."""

import errno
import json
import sqlite3
import sys
import socket
from . import health, diagnostics, maintenance, shutdown, forensic, lifecycle
from contextlib import nullcontext
import secrets
from http.cookies import SimpleCookie, CookieError
from urllib.parse import parse_qs
from .access import Access, COOKIE, TTL, private
from .ledger import event
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from .engine import Engine
from .ledger import Ledger
from .market import ASSETS, MAX_AGE, require
from .risk import command, control, account
from .settlement import stats


def snapshot(store):
    store.gate.inspect()
    now = time.time()
    with store.tx(False) as db:
        mode, c, epoch = control(db)

        def rows(sql):
            return [dict(r) for r in db.execute(sql)]

        latest = rows("select * from sessions order by started desc limit 1")[0]
        markets = {
            r["asset"]: dict(json.loads(r["data"]), at=r["at"])
            for asset in ASSETS
            for r in db.execute(
                "select asset,data,at from decisions where asset=? order by id desc limit 1",
                (asset,),
            )
        }
        for m in markets.values():
            if m.get("session") != latest["id"] or m.get("epoch") != epoch:
                m.update(
                    online=False,
                    signal="ABSTER",
                    status="Aguardando a primeira leitura desta configuração",
                )
            elif m["online"] and (
                now - m.get("stamp", 0) > MAX_AGE or now >= m["start"] + 300
            ):
                m.update(
                    online=False,
                    signal="ABSTER",
                    status="Janela encerrada"
                    if now >= m["start"] + 300
                    else "Cotação expirada",
                )
        orders = rows("select * from portfolio_v3 order by created desc limit 100")
        diagnostics = {
            r[0]: json.loads(r[1])
            for r in db.execute(
                "select id,data from diagnostics where id in (select id from orders order by created desc limit 100)"
            )
        }
        for o in orders:
            o["diagnostic"] = diagnostics.get(o["id"], {})
            if o["state"] == "REJECTED" and not o["diagnostic"].get("reason"):
                # Old intents retain their first quote. Never infer a second price.
                for record in db.execute(
                    "select data from decisions where at=? and asset=?",
                    (o["created"], o["asset"]),
                ):
                    data = json.loads(record[0])
                    if data.get("stage") == "INTENT" and data.get("order") == o["id"]:
                        o["diagnostic"].update(
                            first_ask=data.get(o["side"].lower()), legacy=True
                        )
                        break
                o["diagnostic"]["reason"] = (
                    "Sem cotas até o limite. Registro antigo sem a segunda cotação."
                )
        state = store.gate.status()
        return dict(
            mode="KILL" if state["blocked"] else mode,
            emergency=state,
            config=c,
            epoch=epoch,
            assets=ASSETS,
            session=latest,
            markets=markets,
            account=account(db, now),
            stats=stats(db),
            now=now,
            orders=orders,
            maxAge=MAX_AGE,
            events=rows("select * from events order by id desc limit 50"),
            decisions=rows("select * from decisions order by id desc limit 40"),
        )


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def local(self):
        ip, port = self.server.server_address
        return self.headers.get_all("Host") == [f"{ip}:{port}"] and (
            self.client_address[0] == "127.0.0.1"
            if ip == "127.0.0.1"
            else private(self.client_address[0])
        )

    def session(self):
        try:
            return self.server.access.session(self.headers.get("Cookie", ""))
        except CookieError:
            return None

    def login_form(self, message="", status=200):
        nonce = secrets.token_urlsafe(32)
        body = (
            Path(__file__)
            .with_name("login.html")
            .read_text()
            .replace("NONCE", nonce)
            .replace("MENSAGEM", message)
        )
        self.send(
            body.encode(),
            status,
            "text/html",
            cookie="__Host-login=" + nonce + "; Max-Age=600",
        )

    def send(
        self, body, status=200, kind="application/json", cookie=None, redirect=False
    ):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(status)
        if cookie:
            self.send_header(
                "Set-Cookie", cookie + "; Path=/; HttpOnly; Secure; SameSite=Strict"
            )
        if redirect:
            self.send_header("Location", "/")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
        )
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self.local():
            return self.send({}, 403)
        if self.path in ("/health", "/health/ingestion"):
            srv = self.server
            token = self.headers.get("X-Practice-Probe")
            if self.client_address[0] != srv.server_address[0] or not health.authorized(
                srv.secret, token
            ):
                return self.send({}, 403)
            auth = srv.access.available()
            status = srv.store.gate.status()
            storage_ok = not srv.store.monitor.tripped.is_set()
            if status["blocked"]:
                mode = "KILL"
            else:
                try:
                    with srv.store.tx(False, timeout=0.15) as db:
                        mode = control(db)[0]
                except sqlite3.Error:
                    storage_ok = False
                    mode = srv.pulse.snapshot()["mode"]
            srv.pulse.beat("https", "RESPONDING")
            report = srv.pulse.snapshot()
            report.update(
                nonce=token.split(".")[1],
                mode=mode,
                auth=auth,
                identity=lifecycle.current.identity if lifecycle.current else None,
                engine_alive=srv.worker.is_alive(),
                storage_ok=storage_ok,
                guard_ok=(
                    (status["blocked"] == (mode == "KILL"))
                    and not status["fault"]
                    and not status["publishing"]
                    and (
                        not status["blocked"]
                        or (status["persisted"] and status["recorded"])
                    )
                ),
                generation=srv.generation,
                storage=srv.store.monitor.report,
                journal=srv.store.audit.stats(),
            )
            if (
                self.path == "/health/ingestion"
                and not srv.store.monitor.tripped.is_set()
            ):
                report["ingestion"] = diagnostics.compact(srv.hub)
                report["ingestion"]["sqlite"] = srv.store.timings()
                report["ingestion"]["training"] = diagnostics.progress(
                    srv.hub, srv.store
                )
            return self.send(report)
        session = self.session()
        if not session:
            if self.path == "/":
                return self.login_form()
            return self.send({}, 401)
        if self.path == "/emergency":
            return self.send(
                dict(
                    emergency=self.server.store.gate.inspect(),
                    storage=self.server.store.monitor.report,
                    journal=self.server.store.audit.stats(),
                    csrf=session[2],
                )
            )
        if self.server.store.monitor.tripped.is_set() and self.path in (
            "/state",
            "/research",
            "/agents",
        ):
            return self.send(dict(error="C2 · armazenamento bloqueado"), 503)
        if self.path == "/state":
            return self.send(
                dict(
                    snapshot(self.server.store),
                    storage=self.server.store.monitor.report,
                    journal=self.server.store.audit.stats(),
                    csrf=session[2],
                )
            )
        if self.path == "/agents":
            from .paper import dump

            report = self.server.hub.report()
            with self.server.store.tx(False) as db:
                mode = control(db)[0]
            report.update(
                resources=diagnostics.resources(),
                sqlite=self.server.store.timings(),
                training=diagnostics.progress(self.server.hub, self.server.store),
                http=diagnostics.traffic.report(),
                schema="agents-1",
                at=time.time(),
                beats=self.server.pulse.snapshot()["beats"],
                mode=mode,
                real_blocked=True,
            )
            return self.send(dump(report).encode())
        if self.path == "/research":
            from .research import report

            with self.server.store.tx(False) as db:
                metrics = report(db, time.time())
            return self.send(metrics)
        files = {
            "/": ("index.html", "text/html"),
            "/app.js": ("app.js", "text/javascript"),
        }
        if self.path not in files:
            return self.send({}, 404)
        path, kind = files[self.path]
        self.send(Path(__file__).with_name(path).read_bytes(), kind=kind)

    def do_POST(self):
        try:
            require(
                not self.headers.get_all("Transfer-Encoding")
                and len(self.headers.get_all("Content-Length", [])) == 1,
                "Tamanho inválido",
            )
            length = int(self.headers["Content-Length"])
            require(0 < length <= 4096, "Tamanho inválido")
            body = self.rfile.read(length)
            require(len(body) == length, "Corpo incompleto")
            require(not self.server.retired.is_set(), "Interface encerrada")
            if not self.local() or self.headers.get_all("Origin") != [
                "https://" + self.headers["Host"]
            ]:
                return self.send({}, 403)
            if self.path not in ("/login", "/control", "/logout"):
                return self.send({}, 404)
            if self.path == "/login":
                if self.headers.get_all("Content-Type") != [
                    "application/x-www-form-urlencoded"
                ]:
                    return self.send({}, 403)
                form = parse_qs(body.decode(), max_num_fields=2)
                jar = SimpleCookie(self.headers.get("Cookie", ""))
                if (
                    "__Host-login" not in jar
                    or not form.get("nonce")
                    or not secrets.compare_digest(
                        jar["__Host-login"].value, form["nonce"][0]
                    )
                ):
                    return self.send({}, 403)
                code, token = self.server.access.login(
                    self.client_address[0], form["password"][0]
                )
                if code != 200:
                    return self.login_form(
                        "Muitas tentativas. Aguarde 15 minutos."
                        if code == 429
                        else "Senha incorreta.",
                        code,
                    )
                return self.send(
                    {}, 303, cookie=f"{COOKIE}={token}; Max-Age={TTL}", redirect=True
                )
            session = self.session()
            if not session:
                return self.send({}, 401)
            if self.headers.get_all("Content-Type") != [
                "application/json"
            ] or self.headers.get_all("X-CSRF-Token") != [session[2]]:
                return self.send({}, 403)
            if self.path == "/logout":
                self.server.access.revoke(session[0])
                return self.send({}, cookie=COOKIE + "=; Max-Age=0")
            data = json.loads(body)
            if data["action"] == "RUN":
                require(self.server.worker.is_alive(), "Reinicie o servidor")
                # A pre-upgrade client may only start an untouched profile.
                data.setdefault("epoch", 0)
                require(type(data["epoch"]) is int, "Atualize o painel")
            origin = f"HTTPS · IP {self.client_address[0]} · sessão {session[1]}"
            state = command(
                self.server.store,
                data["action"],
                data.get("settings"),
                origin=origin,
                ticket=data.get("ticket"),
                expected_epoch=data.get("epoch"),
            )
            self.server.wake.set()
            if data["action"] == "KILL":
                ok = state["blocked"] and state["persisted"]
                return self.send(dict(ok=ok, emergency=state), 200 if ok else 503)
        except Exception as e:
            return self.send(
                dict(error=str(e) if type(e) is ValueError else "Comando recusado"), 400
            )
        self.send({"ok": True})


class Retired(Exception):
    pass


class SecureServer(ThreadingHTTPServer):
    request_queue_size = 32
    daemon_threads = True
    block_on_close = False

    def __init__(self, *args):
        self.retired = threading.Event()
        self.active = {}
        self.guard = threading.Lock()
        self.slots = threading.BoundedSemaphore(16)
        self.generation = 1
        self.last_warning = {}
        super().__init__(*args)
        self.socket.setblocking(False)

    def server_activate(self):
        # Last revocation point immediately before listen(2). The CLI's
        # interlock is held across the initial publication and thread start.
        lifecycle.check()
        super().server_activate()

    def server_bind(self):
        # HTTPServer normally calls getfqdn here. Never wait for DNS to rebind a local IP.
        from socketserver import TCPServer

        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address

    def warning(self, kind, detail):
        now = time.monotonic()
        if now - self.last_warning.get(kind, -100) > 10:
            self.last_warning[kind] = now
            health.log(self.root, kind, detail)

    def get_request(self):
        try:
            return super().get_request()
        except BlockingIOError:
            raise
        except OSError as exc:
            self.warning("ACCEPT_ERROR", health.error(exc))
            self.retired.wait(0.05)
            raise

    def handle_error(self, request, client_address):
        import sys

        self.warning("REQUEST_ERROR", health.error(sys.exc_info()[1]))

    def process_request(self, request, address):
        if self.retired.is_set() or not self.slots.acquire(False):
            self.warning("HTTPS_BUSY", "limit=16 or retiring")
            return self.shutdown_request(request)
        with self.guard:
            self.active[request] = (None, time.monotonic())
        try:
            super().process_request(request, address)
        except BaseException:
            self.release(request)
            raise

    def release(self, request):
        request.close()
        with self.guard:
            self.active.pop(request, None)
        self.slots.release()

    def process_request_thread(self, request, address):
        try:
            request.settimeout(3)
            with self.access.tls.wrap_socket(
                request, server_side=True, do_handshake_on_connect=False
            ) as tls:
                with self.guard:
                    self.active[request] = (tls, time.monotonic())
                try:
                    if not self.retired.is_set():
                        tls.do_handshake()
                        self.finish_request(tls, address)
                finally:
                    # Revoke cancellation access before the sole owner closes TLS.
                    with self.guard:
                        self.active[request] = (None, time.monotonic())
        except OSError as exc:
            self.warning(
                "TLS_OR_CLIENT_ERROR",
                health.error(exc) + " " + str(getattr(exc, "reason", None) or "-")[:60],
            )
        except Exception:
            self.handle_error(request, address)
        finally:
            self.release(request)

    def expire(self):
        with self.guard:
            for sock, started in self.active.values():
                if sock is not None and (
                    self.retired.is_set() or time.monotonic() - started > 12
                ):
                    health.disconnect(sock)
            return len(self.active)

    def service_actions(self):
        if self.retired.is_set():
            raise Retired()
        self.expire()
        self.pulse.beat("interface", "ACCEPT_LOOP")


def _prepare(server, root, cfg):
    server.secret = health.key(root)
    server.pulse = health.Pulse()
    server.wake = threading.Event()
    server.done = threading.Event()
    lifecycle.step("STORE_OPEN")
    if lifecycle.current:
        lifecycle.current.store_touched = True
    server.store = Ledger(root / "practice.sqlite", audit=server.audit)
    maintenance.Monitor(root, server.store, cfg)
    lifecycle.step("C1_BOUND")
    lifecycle.step("RECONCILING")
    server.store.recover()
    lifecycle.check()
    with server.store.tx() as db:
        event(db, "SERVER_START", "HTTPS · " + server.access.address)
    lifecycle.check()
    engine = Engine(server.store)
    server.engine = engine
    server.hub = engine.lab.hub
    profile = root / "stream" / "profile"
    if profile.exists():
        try:
            channel, layout = profile.read_text().split()
            require(
                channel in ("trade", "aggTrade") and layout in ("multiplex", "split"),
                "Perfil inválido",
            )
            server.hub.channel = channel
            server.hub.split = layout == "split"
        except (OSError, ValueError):
            server.hub.profile_error = "Perfil inválido. Usando aggTrade multiplex"
    engine.pulse = server.pulse
    engine.lab.pulse = server.pulse

    def run_engine():
        if not server.done.is_set() and (
            not lifecycle.current or not lifecycle.current.revoked()
        ):
            engine.loop(server.wake, server.done)

    server.worker = threading.Thread(target=run_engine, daemon=True)
    lifecycle.step("ENGINE_ARMED")
    # An IP may disappear between supervisor preflight and bind(2).
    # Never fall back to a wildcard, spend restart credit or misclassify
    # another application's occupied port as an unavailable IP.
    until = lifecycle.now() + health.CHECK
    while True:
        lifecycle.check()
        try:
            server.server_bind()  # reserve an address without enabling listen/accept
            break
        except OSError as exc:
            if not lifecycle.current or exc.errno not in (
                errno.EADDRNOTAVAIL,
                errno.ENETDOWN,
                errno.ENETUNREACH,
            ):
                raise
            if lifecycle.now() >= until:
                lifecycle.current.reason = "IP_GONE"
                raise lifecycle.Cancelled() from exc
            time.sleep(0.2)
    lifecycle.step("LISTENER_BOUND")
    with lifecycle.admission():
        server.server_activate()
        lifecycle.check()
        server.worker.start()


def _cancel_prepare(server, notice):
    """No engine, accept loop or periodic task started. Never simulate a full."""
    owner = lifecycle.current
    owner.draining()
    if not owner.store_touched:
        health.log(owner.root, "CANCELLED_BEFORE_STORE", owner.phase)
        owner.finish("BEFORE_STORE")
        return
    trace = shutdown.PreparationTrace(owner.root, notice)
    threading.Thread(target=trace.watch, daemon=True).start()
    try:
        monitor = server.store.monitor
        with trace.stage("emergency"):
            server.store.reconcile_emergency()
        trace.final_check(monitor.cfg["timeout"])
        with trace.stage("storage_full"):
            monitor.finish(trace)
        owner.finish("VERIFIED")
    except BaseException as exc:
        lifecycle.note("PREPARE_DRAIN_FAILED", exc=exc)
        health.log(owner.root, "SHUTDOWN_FAILURE", health.error(exc))
        raise
    finally:
        trace.finished.set()


def start_server(root, port=8501, *, notice=None):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    lifecycle.check()
    lock = (root / "worker.lock").open("a+b")
    try:
        if os.name == "nt":
            import msvcrt

            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        raise RuntimeError("Outra instância já controla o banco")
    server = None
    audit = forensic.Recorder(root)
    try:
        lifecycle.step("WORKER_LOCKED")
        lifecycle.step("PREFLIGHT")
        cfg = maintenance.before(root)
        lifecycle.step("ACCESS_CHECK")
        access = Access(root)
        lifecycle.check()
        server = SecureServer((access.address, port), Handler, False)
        server.root = root
        server.access = access
        server.audit = audit
        server.lock_file = lock
        _prepare(server, root, cfg)
        return server
    except BaseException as exc:
        try:
            if isinstance(exc, lifecycle.Cancelled) and lifecycle.current:
                lifecycle.note(
                    "CANCELLING",
                    state=lifecycle.current.phase,
                    reason=lifecycle.current.reason,
                )
                _cancel_prepare(server, notice)
            else:
                audit.emit("startup_error", error=exc, critical=True)
                lifecycle.note("STARTUP_FAILURE", exc=exc)
        finally:
            if server:
                server.server_close()
            audit.start()
            audit.stop()
            lock.close()
        raise


class Runtime:
    """Own the single engine independently of replaceable HTTPS listeners."""

    def __init__(self, server, *, defer=False):
        self.server = server
        self.address = server.server_address
        self.repair = threading.Event()
        self.request_until = None
        self.budget = health.Window(3, 300)
        self.retry = 0
        self.delay = 1
        self.offline = False
        self.listener = None
        if not defer:
            self.activate()

    def activate(self):
        server = self.server
        server.store.audit.start()
        self.launch()
        server.store.monitor.next_anchor = 0
        server.store.audit.emit(
            "runtime_start",
            incident=forensic.tag(server.store.gate.status()["incident"]),
            python=list(sys.version_info[:3]),
            sqlite=sqlite3.sqlite_version,
        )

    def launch(self):
        def listen(s):
            if (
                s.retired.is_set()
                or s.done.is_set()
                or (lifecycle.current and lifecycle.current.revoked())
            ):
                return
            try:
                s.serve_forever(0.25)
            except Retired:
                pass
            except Exception as exc:
                health.log(s.root, "LISTENER_ERROR", health.error(exc))
            finally:
                health.log(
                    s.root,
                    "LISTENER_EXIT",
                    f"generation={s.generation} retiring={s.retired.is_set()}",
                )

        self.listener = threading.Thread(
            target=listen, args=(self.server,), daemon=True
        )
        if lifecycle.current and lifecycle.current.poll():
            return
        self.listener.start()
        health.log(
            self.server.root, "LISTENER_START", f"generation={self.server.generation}"
        )

    def retire(self, trace=None):
        stage = trace.stage if trace else lambda _: nullcontext()
        s = self.server
        with stage("cancel_https"):
            s.retired.set()
            s.expire()
        with stage("listener_join"):
            if self.listener is not None and self.listener.ident is not None:
                self.listener.join(1)
            if self.listener is not None and self.listener.is_alive():
                raise TimeoutError("Listener ainda ativo")
        with stage("listener_close"):
            s.server_close()
        with stage("handlers"):
            deadline = time.monotonic() + 1
            while s.expire() and time.monotonic() < deadline:
                time.sleep(0.025)
            if (self.listener is not None and self.listener.is_alive()) or s.expire():
                raise TimeoutError("Interface não encerrou")

    def tick(self):
        old = self.server
        monitor = old.store.monitor
        monitor.tick()
        if monitor.tripped.is_set():
            old.done.set()
            old.wake.set()
            old.pulse.beat("engine", "STORAGE_BLOCKED")
        else:
            old.store.reconcile_emergency()
        if not monitor.tripped.is_set() and not old.worker.is_alive():
            old.store.audit.emit(
                "engine_exit",
                critical=True,
                incident=forensic.tag(old.store.gate.status()["incident"]),
            )
            health.log(old.root, "ENGINE_EXIT")
            raise RuntimeError("Motor interrompido")
        if time.monotonic() < self.retry:
            return
        if self.request_until is not None and lifecycle.now() > self.request_until:
            self.repair.clear()
            self.request_until = None
        try:
            listening = old.socket.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN)
        except OSError:
            listening = False
        if (
            self.listener.is_alive()
            and listening
            and not self.repair.is_set()
            and not old.retired.is_set()
        ):
            return
        if not health.local_ip(self.address[0]):
            if not self.offline:
                health.log(old.root, "LISTENER_WAIT_IP")
            self.offline = True
            self.retry = time.monotonic() + 2
            return
        self.offline = False
        if not old.retired.is_set():
            health.log(
                old.root,
                "LISTENER_LOST",
                f"alive={self.listener.is_alive()} listening={listening} requested={self.repair.is_set()} active={len(old.active)}",
            )
            self.retire()
        if not self.budget.take(time.monotonic()):
            health.log(old.root, "LISTENER_LIMIT")
            raise RuntimeError("Limite de recuperações")
        self.repair.clear()
        try:
            new = SecureServer(self.address, Handler, False)
            try:
                new.server_bind()
                with lifecycle.admission():
                    new.server_activate()
            except BaseException:
                new.server_close()
                raise
        except OSError as exc:
            health.log(old.root, "BIND_FAILURE", health.error(exc))
            self.retry = time.monotonic() + self.delay
            self.delay = min(30, 2 * self.delay)
            return
        for attr in (
            "root",
            "access",
            "secret",
            "pulse",
            "hub",
            "store",
            "lock_file",
            "wake",
            "done",
            "worker",
            "engine",
        ):
            setattr(new, attr, getattr(old, attr))
        new.generation = old.generation + 1
        self.server = new
        self.launch()
        if lifecycle.current:
            lifecycle.check()
            lifecycle.current.send("LISTENER", new.generation)
        self.delay = 1
        health.log(old.root, "LISTENER_RECOVERED", f"generation={new.generation}")

    def close(self, reason, timeout=5, trace=None):
        try:
            return self._close(reason, timeout, trace)
        except BaseException as exc:
            audit = self.server.store.audit
            audit.emit("shutdown_error", error=exc, critical=True)
            audit.stop()
            raise

    def _close(self, reason, timeout, trace):
        s = self.server
        trace = trace or shutdown.Trace(self)
        monitor = s.store.monitor
        s.done.set()
        s.wake.set()
        self.retire(trace)
        with trace.stage("engine_join"):
            s.worker.join(timeout)
            if (
                s.worker.is_alive()
                or getattr(s.engine, "shutdown_step", "done") != "done"
            ):
                raise TimeoutError("Motor não encerrou")
        with trace.stage("storage_drain"):
            monitor.drain()
        if not monitor.tripped.is_set():
            with trace.stage("emergency"):
                s.store.reconcile_emergency()
            with trace.stage("exit_record"):
                with s.store.tx() as db:
                    event(db, "SERVER_EXIT", reason)
            trace.final_check(monitor.cfg["timeout"])
            with trace.stage("storage_full"):
                monitor.finish(trace)
        else:
            health.log(s.root, "STORAGE_EXIT", "BLOCKED")
        audit = s.store.audit
        audit.emit("runtime_stop", blocked=monitor.tripped.is_set())
        stats = audit.stop()
        if stats["failed"] or stats["dropped"] or stats["fragments"]:
            try:
                health.log(s.root, "S2_DEGRADED", json.dumps(stats))
            except OSError:
                pass
        with trace.stage("unlock"):
            s.lock_file.close()
        return not monitor.tripped.is_set()


def serve():
    notice = shutdown.notice_pipe()
    root = Path.home() / ".poly-practice"
    owner = lifecycle.current
    if owner is None:
        lifecycle.bootstrap(lambda: 0)
        owner = lifecycle.current
    try:
        server = start_server(root, notice=notice)
    except lifecycle.Cancelled:
        if not owner.cleared:
            owner.finish("BEFORE_STORE")
        if notice:
            notice.close()
        return

    # From this point the engine may already own live helpers. Failures
    # starting the listener must also pass through the bounded S1 drain.
    runtime = Runtime(server, defer=True)
    reason = "Falha técnica"
    try:
        runtime.activate()
        lifecycle.step("ACCEPTING")
        print(
            "Prática · https://" + runtime.server.access.address + ":8501", flush=True
        )
        while not owner.poll():
            if owner.repair_for(runtime.server.generation):
                runtime.request_until = owner.request_until
                runtime.repair.set()
            runtime.tick()
            owner.cycle(server.pulse)
            time.sleep(0.25)
        reason = "Encerramento solicitado"
    except lifecycle.Cancelled:
        reason = "Encerramento solicitado"
    except Exception as exc:
        runtime.server.store.audit.emit("runtime_failure", error=exc, critical=True)
        health.log(root, "RUNTIME_FAILURE", health.error(exc))
        raise
    finally:
        trace = shutdown.Trace(runtime, notice)
        threading.Thread(target=trace.watch, daemon=True).start()
        try:
            owner.draining()
            lifecycle.note("DRAINING", reason=owner.reason)
            health.log(root, "SERVER_EXIT", reason)
            if not runtime.close(reason, trace=trace):
                raise RuntimeError("C2 · bloqueado")
            owner.finish("VERIFIED")
        except Exception as exc:
            try:
                lifecycle.note("SHUTDOWN_FAILURE", exc=exc)
                health.log(root, "SHUTDOWN_FAILURE", health.error(exc))
                trace.stacks("abort")
            finally:
                os._exit(70)
        finally:
            trace.finished.set()
            if notice:
                notice.close()
