"""Disposable HTTPS KILL test. Does not open the installed profile or use market data."""

import json
import secrets
import sqlite3
import ssl
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.append(str(Path(__file__).resolve().parents[1]))
from practice import access, engine, web  # noqa: E402
from tests.test_server import Browser  # noqa: E402


@contextmanager
def disposable():
    with (
        TemporaryDirectory() as folder,
        patch.object(engine.Engine, "loop", lambda self, wake, done: done.wait()),
    ):
        root = Path(folder)
        password = secrets.token_urlsafe(24)
        ca = access.provision(root, password)
        runtime = web.Runtime(web.start_server(root, 0))
        try:
            b = Browser(ca, runtime.address[1])
            yield runtime, b, password
        finally:
            runtime.close("P0 probe")


def check(ok):
    if not ok:
        raise RuntimeError("Falha na verificação de emergência")


def probe(n):
    activation, https = [], []
    with disposable() as (runtime, b, password):
        check(b.login(password)[0] == 303)
        store = runtime.server.store
        for i in range(n):
            check(b.request("/control", dict(action="RUN", epoch=i * 3))[0] == 200)
            with store.tx() as db:
                start = time.monotonic_ns()
                code, body, _ = b.request("/control", dict(action="KILL"))
                https.append((time.monotonic_ns() - start) / 1e6)
                e = json.loads(body)["emergency"]
                activation.append(e["activation_ms"])
                check(
                    code == 200
                    and e["blocked"]
                    and e["persisted"]
                    and not e["recorded"]
                )
                check(db.execute("select mode from control").fetchone()[0] == "RUN")
                check(json.loads(b.request("/state")[1])["mode"] == "KILL")
            runtime.tick()
            runtime.tick()
            check(json.loads(b.request("/emergency")[1])["emergency"]["recorded"])
            check(
                b.request(
                    "/control",
                    dict(action="RESET", ticket=e["ticket"], epoch=i * 3 + 2),
                )[0]
                == 200
            )
        with store.tx(False) as db:
            check(
                db.execute("select count(*) from events where kind='KILL'").fetchone()[
                    0
                ]
                == n
            )
            check(db.execute("pragma integrity_check").fetchone()[0] == "ok")
            for table in ("orders", "receipts", "fills", "sales", "lab_orders"):
                check(not db.execute("select 1 from " + table).fetchone())

    def summary(values):
        from math import ceil

        return {
            f"p{k}": sorted(values)[ceil(len(values) * k / 100) - 1]
            for k in (50, 95, 99, 100)
        }

    result = dict(
        python=sys.version.split()[0],
        tls=ssl.OPENSSL_VERSION,
        sqlite=sqlite3.sqlite_version,
        n=n,
        disposable=True,
        memory_ms=summary(activation),
        https_ms=summary(https),
        recorded_once=n,
        integrity="ok",
    )
    print(json.dumps(result, indent=2))
    check(result["memory_ms"]["p99"] < 50 and result["https_ms"]["p99"] < 1000)


if __name__ == "__main__":
    probe(100)
