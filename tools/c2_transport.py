"""Controle HTTPS local sem Upgrade. Origem WSS de teste, sem tocar no perfil real."""

from pathlib import Path
import ssl
import socket
import time
import threading
import secrets
import tempfile
import json
import sqlite3
import sys
from collections import Counter
from contextlib import closing

sys.path.insert(0, str(Path.cwd()))
from practice import access, feeds, risk

sys.path.append(str(Path.home() / ".poly-practice/stream"))
from websockets.server import ServerProtocol
from practice.ledger import Ledger


import websockets
from practice.transport import Broker

if not __debug__:
    raise SystemExit("Utilize HOME descartável")
count = int(sys.argv[1])
fast = sys.argv[2] == "accelerated"
ping = sys.argv[2] == "ping"


def once(root, ctx, tls, i):
    path = root / f"c2-{i}.sqlite"
    s = Ledger(path)
    risk.command(s, "PAUSE")
    before = path.read_bytes()
    stop = threading.Event()
    finish = threading.Event()
    ready = threading.Event()
    cache = Counter()
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(8)

        def accept():
            with (
                listener.accept()[0] as tcp,
                tls.wrap_socket(tcp, server_side=True) as server,
            ):
                header = server.recv(4096)
                if not header.startswith(b"GET "):
                    return
                if ping:
                    proto = ServerProtocol()
                    proto.receive_data(header)
                    req = proto.events_received()[0]
                    proto.send_response(proto.accept(req))
                    for buf in proto.data_to_send():
                        server.sendall(buf)
                ready.set()
                finish.wait(31 if ping else 7)

        def churn():
            if not ready.wait(7):
                return
            time.sleep(25.7 if ping else (0.045 if fast else 4.8))
            while not finish.is_set():
                try:
                    with s.tx(False) as db:
                        db.execute("select mode from control").fetchone()
                        time.sleep(0.0003)
                    cache["reads"] += 1
                except sqlite3.DatabaseError as exc:
                    cache[type(exc).__name__] += 1
                    return

        broker = Broker(
            Path(websockets.__file__).resolve().parents[1],
            loopback=(listener.getsockname()[1], ca),
        )

        def local(url, **opts):
            if fast:
                opts["open_timeout"] = 0.1
            return broker(url, **opts)

        hub = feeds.Hub(local, "trade")
        hub.stop = stop
        hub.series = {"btc": feeds.Series()}
        note = hub.note_error

        def observed(*args):
            note(*args)
            stop.set()

        hub.note_error = observed
        tasks = [threading.Thread(target=f) for f in (accept, churn)]
        for t in tasks:
            t.start()
        hub.listen(stop, ("btc",))
        finish.set()
        for t in tasks:
            t.join(9)
            assert not t.is_alive()
    after = path.read_bytes()
    assert before[24:] == after[24:]
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            verdict = db.execute("pragma integrity_check").fetchone()[0]
    except sqlite3.DatabaseError as e:
        verdict = str(e)
    print(
        json.dumps(
            dict(
                ipc=broker.status(),
                trial=i,
                fast=fast,
                ping=ping,
                sqlite=sqlite3.sqlite_version,
                ssl=ssl.OPENSSL_VERSION,
                py=sys.version.split()[0],
                ws=websockets.__version__,
                upgrade_request=ready.is_set(),
                events=hub.errors,
                ops=cache,
                first5=after[:5].hex(),
                suffix_equal=after[24:] == before[24:],
                integrity=verdict,
            )
        ),
        flush=True,
    )
    assert ready.is_set() and cache["reads"] and verdict == "ok"
    assert hub.errors["WS_keepalive_timeout" if ping else "WS_TimeoutError"] == 1, (
        hub.errors
    )
    assert broker.stats["spawned"] == broker.stats["reaped"] == 1


with tempfile.TemporaryDirectory() as d:
    root = Path(d)
    ca = access.provision(root, secrets.token_urlsafe(24))
    ctx = ssl.create_default_context(cafile=str(ca))
    ctx.verify_flags |= ssl.VERIFY_X509_STRICT
    peer = access.Access(root).tls
    for i in range(count):
        once(root, ctx, peer, i)
