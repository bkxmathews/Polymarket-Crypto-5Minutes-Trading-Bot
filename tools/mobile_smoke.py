"""Optional Chromium smoke test using a temporary home and no browser profile."""

import tempfile, subprocess, time, sys, os
from playwright.sync_api import sync_playwright

with tempfile.TemporaryDirectory() as home, sync_playwright() as pw:
    env = {
        "HOME": home,
        "PATH": os.environ["PATH"],
        "MARKET_BUY_USD": "-1",
        "LIVE": "1",
    }
    p = subprocess.Popen([sys.executable, "-I", "-S", "run.py"], env=env)
    try:
        time.sleep(0.7)
        assert p.poll() is None
        browser = pw.chromium.launch(executable_path="/usr/bin/chromium", headless=True)
        page = browser.new_page(viewport={"width": 360, "height": 780}, is_mobile=True)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto("http://127.0.0.1:8501")
        page.get_by_text("Encerrado", exact=True).wait_for(timeout=4000)
        # Exercise both a legacy and a current rejection on a disposable ledger.
        import json, sqlite3

        with sqlite3.connect(home + "/.poly-practice/practice.sqlite") as db:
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
        page.get_by_text("Configurações", exact=True).click()
        assert not page.locator("#adaptive").is_checked()
        page.locator("#adaptive").check()
        page.locator("#aeth").check()
        page.locator("#fstake").fill("2")
        page.get_by_text("Salvar parâmetros").click()
        page.get_by_text("Limites incompatíveis").wait_for(timeout=3000)
        page.locator("#fstake").fill("1")
        page.get_by_text("Salvar parâmetros").click()
        page.get_by_text("Preferências salvas.").wait_for(timeout=3000)
        assert page.request.get("http://127.0.0.1:8501/state").json()["config"][
            "adaptive_exit"
        ]
        metrics = page.request.get("http://127.0.0.1:8501/research").json()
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
        page.get_by_text("Encerrar", exact=True).click()
        page.get_by_text("Encerrado", exact=True).wait_for(timeout=3000)
        assert not errors, errors
        print("OK 360px tabs, controls, emergency reload")
        browser.close()
    finally:
        p.terminate()
        p.wait()
