"""Single-user HTTPS dashboard, separate worker and emergency control."""

import json
import secrets
import ssl
import signal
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
    now = time.time()
    with store.tx(False) as db:
        mode, c, epoch = control(db)

        def rows(sql):
            return [dict(r) for r in db.execute(sql)]

        latest = rows("select * from sessions order by started desc limit 1")[0]
        markets = {
            r["asset"]: dict(json.loads(r["data"]), at=r["at"])
            for r in db.execute(
                "select * from decisions where id in (select max(id) from decisions group by asset)"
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
        return dict(
            mode=mode,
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
        session = self.session()
        if not session:
            if self.path == "/":
                return self.login_form()
            return self.send({}, 401)
        if self.path == "/state":
            return self.send(dict(snapshot(self.server.store), csrf=session[2]))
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
            origin = f"HTTPS · IP {self.client_address[0]} · sessão {session[1]}"
            command(
                self.server.store, data["action"], data.get("settings"), origin=origin
            )
            self.server.wake.set()
        except Exception as e:
            return self.send(
                dict(error=str(e) if type(e) == ValueError else "Comando recusado"), 400
            )
        self.send({"ok": True})


class SecureServer(ThreadingHTTPServer):
    # A stalled TLS handshake must not block the accept loop or the worker.
    def process_request(self, request, address):
        if not self.slots.acquire(False):
            return self.shutdown_request(request)
        try:
            super().process_request(request, address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            request.settimeout(5)
            with self.access.tls.wrap_socket(request, server_side=True) as tls:
                self.finish_request(tls, address)
        except (ssl.SSLError, OSError):
            pass
        finally:
            request.close()
            self.slots.release()

    def service_actions(self):
        if not self.worker.is_alive() and not self.done.is_set():
            raise RuntimeError("Motor interrompido")


def start_server(root, port=8501):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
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
    try:
        access = Access(root)
        server = SecureServer((access.address, port), Handler)
    except BaseException:
        lock.close()
        raise
    server.slots = threading.BoundedSemaphore(16)
    server.access = access
    server.lock_file = lock
    try:
        server.store = Ledger(root / "practice.sqlite")
        server.store.recover()
        with server.store.tx() as db:
            event(db, "SERVER_START", "HTTPS · " + access.address)
    except BaseException:
        server.server_close()
        lock.close()
        raise
    server.wake = threading.Event()
    server.done = threading.Event()
    server.worker = threading.Thread(
        target=Engine(server.store).loop, args=(server.wake, server.done), daemon=True
    )
    server.worker.start()
    return server


def serve():
    server = start_server(Path.home() / ".poly-practice")
    print("Prática · https://" + server.access.address + ":8501", flush=True)

    def terminate(*args):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, terminate)
    reason = "Falha técnica"
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        reason = "Encerramento solicitado"
    finally:
        server.done.set()
        server.wake.set()
        server.server_close()
        server.worker.join()
        with server.store.tx() as db:
            event(db, "SERVER_EXIT", reason)
        server.lock_file.close()
