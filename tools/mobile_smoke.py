"""Optional Chromium smoke test using a temporary home and an isolated temporary profile."""

import tempfile
import subprocess
import time
import sys
import os
from playwright.sync_api import sync_playwright
from pathlib import Path
from contextlib import closing
import secrets

sys.path.append(str(Path(__file__).resolve().parents[1]))
from practice.access import provision

ip = sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1"
url = "https://" + ip + ":8501"

with tempfile.TemporaryDirectory() as home, sync_playwright() as pw:
    env = {
        "HOME": home,
        "PATH": os.environ["PATH"],
        "MARKET_BUY_USD": "-1",
        "LIVE": "1",
    }
    password = secrets.token_urlsafe(24)
    ca = provision(Path(home) / ".poly-practice", password, ip)
    nss = Path(home) / ".pki/nssdb"
    nss.mkdir(parents=True)
    subprocess.run(
        ["certutil", "-N", "-d", "sql:" + str(nss), "--empty-password"], check=True
    )
    subprocess.run(
        [
            "certutil",
            "-A",
            "-d",
            "sql:" + str(nss),
            "-t",
            "C,,",
            "-n",
            "practice",
            "-i",
            str(ca),
        ],
        check=True,
    )
    p = subprocess.Popen([sys.executable, "-I", "-S", "run.py"], env=env)
    try:
        time.sleep(0.7)
        assert p.poll() is None

        def launch():
            return pw.chromium.launch_persistent_context(
                str(Path(home) / "profile"),
                executable_path="/usr/bin/chromium",
                headless=True,
                env=env,
                args=["--no-proxy-server"],
                viewport={"width": 360, "height": 780},
                is_mobile=True,
            )

        browser = launch()
        page = browser.pages[0]
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(url)
        page.locator("input[type=password]").fill(password, timeout=3000)
        page.get_by_text("Entrar", exact=True).click()
        page.get_by_text("Encerrado", exact=True).wait_for(timeout=4000)
        # Exercise both a legacy and a current rejection on a disposable ledger.
        import json
        import sqlite3

        with (
            closing(sqlite3.connect(home + "/.poly-practice/practice.sqlite")) as db,
            db,
        ):
            for i in (1, 2):
                oid = "demo" + str(i)
                db.execute(
                    "insert into orders values(?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        oid,
                        "btc",
                        i * 300,
                        oid,
                        "{}",
                        "DOWN",
                        "22",
                        1000000,
                        ".18",
                        350 + i,
                        "REJECTED",
                    ),
                )
                db.execute(
                    "insert into decisions(at,asset,data) values(?,?,?)",
                    (
                        350 + i,
                        "btc",
                        json.dumps(
                            dict(
                                stage="INTENT",
                                order=oid,
                                down=".16",
                                online=False,
                                reason="Demo",
                                start=300,
                                signal="DOWN",
                            )
                        ),
                    ),
                )
            db.execute(
                "insert into diagnostics values(?,?)",
                (
                    "demo2",
                    json.dumps(
                        dict(
                            first_ask=".16",
                            ask=".19",
                            quantity_available=0,
                            reason="Ask 0.19 > limite 0.18",
                        )
                    ),
                ),
            )
        page.reload()
        page.get_by_text("Operações", exact=True).click()
        page.get_by_text("Ask 0.19 > limite 0.18", exact=True).wait_for(timeout=3500)
        page.get_by_text("Registro antigo", exact=False).wait_for(timeout=3500)
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        for name in [
            "Mercados",
            "Operações",
            "Desempenho",
            "Configurações",
            "Logs",
            "Painel",
        ]:
            page.get_by_text(name, exact=True).click()
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth"), (
                name
            )
        page.get_by_text("Agentes", exact=True).click()
        page.get_by_text("Especialistas F6", exact=True).wait_for(timeout=5000)
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        page.get_by_text("Desempenho", exact=True).click()
        page.get_by_text("Comparar estratégias", exact=True).click()
        page.get_by_text("Aguardando primeira amostra F5.", exact=True).wait_for(
            timeout=4000
        )
        page.get_by_text("Configurações", exact=True).click()
        assert not page.locator("#adaptive").is_checked()
        page.locator("#adaptive").check()
        page.locator("#aeth").check()
        page.locator("#fper_order").fill("20")
        page.get_by_text("Salvar parâmetros").click()
        page.get_by_text("Limites incompatíveis").wait_for(timeout=3000)
        page.locator("#fper_order").fill("4")
        page.get_by_text("Salvar parâmetros").click()
        page.get_by_text("Preferências salvas.").wait_for(timeout=3000)
        assert page.evaluate("fetch('/state').then(r=>r.json())")["config"][
            "adaptive_exit"
        ]
        metrics = page.evaluate("fetch('/research').then(r=>r.json())")
        assert metrics["orders"] == 2 and metrics["horizons"]["0"]["brier"] is None
        page.get_by_text("Painel", exact=True).click()
        page.get_by_role("heading", name="ETH", exact=True).wait_for(timeout=3000)
        page.get_by_text("Parada de emergência").click()
        page.get_by_text("Emergência", exact=True).wait_for(timeout=3000)
        page.reload()
        page.get_by_text("Emergência", exact=True).wait_for(timeout=3000)
        page.locator("[data-c=RESET]").click()
        page.get_by_text("Iniciar", exact=True).click()
        page.get_by_text("Em execução", exact=True).wait_for(timeout=3000)
        page.get_by_text("Pausar", exact=True).click()
        page.get_by_text("Pausado", exact=True).wait_for(timeout=3000)
        page.get_by_text("Agentes", exact=True).click()
        page.get_by_text("Binance · BTCUSDT · fechamento 5 s", exact=True).wait_for(
            timeout=15000
        )
        agent_state = page.evaluate("fetch('/agents').then(r=>r.json())")
        assert agent_state["real_blocked"] and agent_state["mode"] == "PAUSE"
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        assert "btc" in agent_state["training"]["by_asset"]
        page.get_by_text("Avaliar fora da amostra", exact=True).click()
        page.get_by_text("Sem amostra prospectiva comum", exact=True).first.wait_for(
            timeout=8000
        )
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        print("Agents tab active, HTTPS PAUSE and matched scores verified")
        browser.close()
        with (
            closing(sqlite3.connect(home + "/.poly-practice/practice.sqlite")) as db,
            db,
        ):

            def sample():
                return db.execute(
                    "select heartbeat,(select count(*) from decisions) from sessions"
                ).fetchone()

            start = sample()
            for _ in range(45):
                time.sleep(0.5)
                end = sample()
                if end[0] > start[0] and end[1] > start[1]:
                    break
            assert end[0] > start[0] and end[1] > start[1], (start, end)
            print("Browser closed, new decisions", end[1] - start[1])
        browser = launch()
        page = browser.pages[0]
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(url)
        page.get_by_text("Pausado", exact=True).wait_for(timeout=4000)
        page.get_by_text("Encerrar", exact=True).click()
        page.get_by_text("Encerrado", exact=True).wait_for(timeout=3000)
        page.locator("#logout").click()
        page.get_by_text("Entrar", exact=True).wait_for(timeout=3000)
        assert page.evaluate("fetch('/state').then(r=>r.status)") == 401
        assert not errors, errors
        print("OK 360px tabs, controls, emergency reload")
        browser.close()
    finally:
        p.terminate()
        p.wait()
