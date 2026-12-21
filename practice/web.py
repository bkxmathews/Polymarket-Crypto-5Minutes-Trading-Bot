"""Single-user loopback dashboard, separate worker and emergency control."""

import json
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
        return self.headers.get("Host") in (
            "localhost:" + str(self.server.server_port),
            "127.0.0.1:" + str(self.server.server_port),
        )

    def send(self, body, status=200, kind="application/json"):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self.local():
            return self.send({}, 403)
        if self.path == "/state":
            return self.send(snapshot(self.server.store))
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
        if not (
            self.local()
            and self.path == "/control"
            and self.headers.get("Origin") == "http://" + self.headers["Host"]
            and self.headers.get("Content-Type") == "application/json"
        ):
            return self.send({}, 403)
        try:
            length = int(self.headers.get("Content-Length", 0))
            require(0 < length <= 4096, "Tamanho inválido")
            data = json.loads(self.rfile.read(length))
            if data["action"] == "RUN":
                require(self.server.worker.is_alive(), "Reinicie o servidor")
            command(self.server.store, data["action"], data.get("settings"))
            self.server.wake.set()
        except Exception as e:
            return self.send(
                dict(error=str(e) if type(e) == ValueError else "Comando recusado"), 400
            )
        self.send({"ok": True})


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
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.lock_file = lock
    server.store = Ledger(root / "practice.sqlite")
    server.store.recover()
    server.wake = threading.Event()
    server.done = threading.Event()
    server.worker = threading.Thread(
        target=Engine(server.store).loop, args=(server.wake, server.done), daemon=True
    )
    server.worker.start()
    return server


def serve():
    server = start_server(Path.home() / ".poly-practice")
    print("Prática local · http://127.0.0.1:8501", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.done.set()
        server.wake.set()
        server.server_close()
        server.worker.join()
        server.lock_file.close()
