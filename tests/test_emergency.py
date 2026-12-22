"""P0 interleavings on disposable profiles. No elapsed-time sleeps or exchange calls."""

import json
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch

from practice import emergency, engine, paper, risk
from practice.ledger import Intent, Ledger, UNIT
from tests import test_phase3, test_phase4
from tests.samples import depth, gamma, m
from tools.phase631_probe import disposable


def scalar(store, sql):
    with store.tx(False) as db:
        return db.execute(sql).fetchone()[0]


class Emergency(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "db"
        self.s = Ledger(self.path)
        risk.command(self.s, "RUN")
        self.intent = Intent(m, "UP", "11", UNIT, D(".51"), 350, 1)

    def kill(self):
        return risk.command(self.s, "KILL")

    def order(self):
        oid = self.s.reserve(self.intent, 350)
        self.assertTrue(self.s.ack(oid))
        return oid

    def interrupt(self, store, call, *, after=False):
        # Stop between the last writes and admission, or immediately after
        # the logical admission point while the SQLite writer is still held.
        arrive, release = threading.Event(), threading.Event()
        original = store.gate.admit
        n = 0

        def pause(*args):
            nonlocal n
            n += 1
            if n != 2:
                return original(*args)
            if after:
                original(*args)
            arrive.set()
            if not release.wait(5):
                raise TimeoutError()
            if not after:
                original(*args)

        with patch.object(store.gate, "admit", pause), ThreadPoolExecutor(1) as pool:
            task = pool.submit(call)
            try:
                self.assertTrue(arrive.wait(3))
                state = risk.command(store, "KILL")
                self.assertTrue(state["blocked"] and state["persisted"])
                self.assertFalse(state["recorded"])
            finally:
                release.set()
            if after:
                task.result(timeout=3)
            else:
                with self.assertRaises(emergency.Blocked):
                    task.result(timeout=3)
        self.assertTrue(store.reconcile_emergency()["recorded"])
        self.assertEqual(scalar(store, "select mode from control"), "KILL")

    def test_during_analysis(self):
        e = engine.Engine(self.s)
        original = engine.analyze

        def stop(*args):
            self.kill()
            return original(*args)

        with (
            patch("practice.engine.analyze", side_effect=stop) as seen,
            patch(
                "practice.engine.get",
                return_value=gamma() | {"outcomePrices": [".5", ".5"]},
            ),
            patch(
                "practice.engine.book",
                lambda market, side: depth(side, 50 if side == "UP" else 51),
            ),
            patch("time.time", return_value=350),
        ):
            e.scan("btc", "RUN", risk.config({}), 1)
        seen.assert_called_once()
        self.assertEqual(scalar(self.s, "select count(*) from orders"), 0)
        self.assertEqual(scalar(self.s, "select count(*) from lab_orders"), 0)

    def test_inside_validation(self):
        original = risk.validate

        def stop(*args):
            original(*args)
            self.kill()

        with (
            patch.object(risk, "validate", side_effect=stop) as invoked,
            self.assertRaises(emergency.Blocked),
        ):
            self.s.reserve(self.intent, 350)
        invoked.assert_called_once()
        self.assertEqual(scalar(self.s, "select count(*) from orders"), 0)

    def test_intent_rolled_back(self):
        self.interrupt(self.s, lambda: self.s.reserve(self.intent, 350))
        self.assertEqual(scalar(self.s, "select count(*) from orders"), 0)

    def test_ack_rolled_back(self):
        oid = self.s.reserve(self.intent, 350)
        self.interrupt(self.s, lambda: self.s.ack(oid))
        self.assertEqual(scalar(self.s, "select state from orders"), "CANCELLED")

    def test_uncommitted_receipt(self):
        oid = self.order()
        self.interrupt(self.s, lambda: self.s.match(oid, depth(), 350))
        for table in ("receipts", "fills"):
            self.assertEqual(scalar(self.s, "select count(*) from " + table), 0)

    def test_already_admitted_receipt(self):
        oid = self.order()
        self.interrupt(
            self.s, lambda: self.s.match(oid, depth(), 350, True), after=True
        )
        for _ in range(2):
            Ledger(self.path).recover()
        for table in ("receipts", "fills"):
            self.assertEqual(scalar(self.s, "select count(*) from " + table), 1)
        self.assertEqual(scalar(self.s, "select mode from control"), "KILL")

    def test_sale(self):
        v = test_phase3.Phase3()
        v.setUp()
        self.addCleanup(v.doCleanups)
        v.prepare()
        self.interrupt(v.s, v.sell)
        self.assertEqual(scalar(v.s, "select count(*) from sales"), 0)
        self.assertEqual(scalar(v.s, "select count(*) from fills"), 1)

    def test_lab_all_stages(self):
        for step in range(4):
            v = test_phase4.Venue()
            v.setUp()
            self.addCleanup(v.doCleanups)

            def perform(db, stage):
                if stage == 0:
                    self.assertEqual(v.buy(db), "PENDING")
                elif stage == 1:
                    paper.advance(db, m, v.pair(355, 10, 12), v.c, 2, 355)
                elif stage == 2:
                    f = dict(
                        remaining=230,
                        momentum=D("-.1"),
                        rms=D(".02"),
                        imbalance=D("-.3"),
                    )
                    p = v.p | dict(up=D(".2"), down=D(".8"), low=D(".1"), high=D(".3"))
                    self.assertEqual(
                        paper.monitor(db, m, v.pair(370, 51), p, f, v.c, 2, 370),
                        "Venda proposta",
                    )
                else:
                    paper.advance(db, m, v.pair(375, 51), v.c, 2, 375)
                    self.assertGreater(
                        db.execute("select sold from lab_orders").fetchone()[0], 0
                    )

            with v.store.tx() as db:
                for stage in range(step):
                    perform(db, stage)

            def call():
                with v.store.tx() as db:
                    perform(db, step)

            self.interrupt(v.store, call)
            self.assertEqual(
                scalar(
                    v.store,
                    "select count(*) from lab_orders where sold>0 or state='PENDING'",
                ),
                0,
            )
            self.assertEqual(
                scalar(v.store, "select count(*) from lab_orders where qty>0"),
                int(step >= 2),
            )

    def test_concurrent_run(self):
        risk.command(self.s, "PAUSE")
        self.interrupt(self.s, lambda: risk.command(self.s, "RUN"))

    def test_concurrent_pause(self):
        self.interrupt(self.s, lambda: risk.command(self.s, "PAUSE"))

    def test_repeated_kills_while_writer_busy(self):
        with self.s.tx(), ThreadPoolExecutor(8) as pool:
            states = list(pool.map(lambda _: self.kill(), range(12)))
            self.assertTrue(all(r["blocked"] and not r["recorded"] for r in states))
            self.assertEqual(len({r["incident"] for r in states}), 1)
        self.s.reconcile_emergency()
        self.s.reconcile_emergency()
        self.assertEqual(
            scalar(self.s, "select count(*) from events where kind='KILL'"), 1
        )

    def test_memory_precedes_disk(self):
        with ThreadPoolExecutor(1) as pool:
            with self.s.gate.exclusive():
                task = pool.submit(self.kill)
                until = time.monotonic() + 0.3
                while not self.s.gate.status()["blocked"] and time.monotonic() < until:
                    threading.Event().wait(0.001)
                self.assertTrue(self.s.gate.status()["publishing"])
                with self.assertRaises(emergency.Blocked):
                    self.s.reserve(self.intent, 350)
            self.assertTrue(task.result()["persisted"])

    def test_missing_corrupt_private(self):
        for i, change in enumerate(("unlink", "damage", "permissions", "lock")):
            s = Ledger(self.path.parent / str(i))
            r = s.gate.path
            self.assertEqual(r.stat().st_mode & 0o777, 0o600)
            self.assertEqual(s.gate.lock.stat().st_mode & 0o777, 0o600)
            if change == "unlink":
                r.unlink()
            elif change == "damage":
                r.write_bytes(b"CLEAR")
            elif change == "permissions":
                r.chmod(0o644)
            else:
                s.gate.lock.unlink()
            with self.assertRaises(emergency.Blocked):
                risk.command(s, "RUN")
            self.assertTrue(s.gate.status()["blocked"])
            self.assertFalse(s.gate.status()["persisted"])
            self.assertTrue(Ledger(s.path).gate.status()["blocked"])

    def child(self, code, rc=0):
        setup = "import sys,os;sys.path.append('.');from practice import emergency;from practice.ledger import Ledger;from practice.risk import command;path=sys.argv[1];"
        p = subprocess.run(
            [sys.executable, "-I", "-S", "-c", setup + code, str(self.path)],
            timeout=10,
            capture_output=True,
        )
        self.assertEqual(p.returncode, rc, p.stderr)
        return p.stdout

    def test_crash_before_replace(self):
        self.child(
            "s=Ledger(path);os.replace=lambda *a: os._exit(41);command(s,'KILL')", 41
        )
        self.child(
            "s=Ledger(path);s.recover();assert s.gate.status()['blocked'] and not s.gate.status()['persisted']"
        )
        with self.assertRaises(emergency.Blocked):
            self.s.reserve(self.intent, 350)

    def test_cross_process_after_publish_before_history(self):
        with self.assertRaises(emergency.Blocked), self.s.tx() as db:
            emergency.protect(db)
            self.child("g=emergency.shared(path);g.trip('test');os._exit(42)", 42)
        self.child("s=Ledger(path);s.recover();assert s.gate.status()['recorded']")
        self.assertEqual(scalar(self.s, "select mode from control"), "KILL")
        self.assertEqual(
            scalar(self.s, "select count(*) from events where kind='KILL'"), 1
        )

    def test_unavailable_sqlite_and_restart(self):
        with patch.object(self.s, "connect", side_effect=sqlite3.OperationalError()):
            state = self.kill()
        self.assertTrue(
            state["blocked"] and state["persisted"] and not state["recorded"]
        )
        self.child("s=Ledger(path);s.recover();assert s.gate.status()['blocked']")
        self.s.reconcile_emergency()
        self.assertEqual(
            scalar(self.s, "select count(*) from events where kind='KILL'"), 1
        )

    def test_migration(self):
        for mode in ("KILL", "PAUSE", "STOP", "RUN"):
            path = self.path.parent / mode
            with closing(sqlite3.connect(path)) as db, db:
                db.execute(
                    "create table control(id integer primary key,mode text,config text,epoch integer)"
                )
                db.execute(
                    "insert into control values(1,?,?,54)",
                    (mode, json.dumps(risk.DEFAULT)),
                )
            s = Ledger(path)
            s.recover()
            self.assertEqual(
                scalar(s, "select mode from control"),
                "PAUSE" if mode == "RUN" else mode,
            )
            self.assertEqual(s.gate.status()["blocked"], mode == "KILL")
            self.assertEqual(
                scalar(s, "select config from control"), json.dumps(risk.DEFAULT)
            )
            if mode == "KILL":
                self.assertTrue(s.gate.status()["persisted"])
                with self.assertRaises(emergency.Blocked):
                    risk.command(s, "RUN")

    def test_interrupted_reset_reasserted_once(self):
        self.kill()
        self.child(
            "s=Ledger(path);os.replace=lambda *a:os._exit(43);command(s,'RESET',ticket=s.gate.status()['ticket'])",
            43,
        )
        for _ in range(2):
            self.child(
                "s=Ledger(path);s.recover();assert s.gate.status()['blocked'] and not s.gate.status()['persisted']"
            )
        self.assertEqual(scalar(self.s, "select mode from control"), "KILL")
        for kind in ("KILL", "EMERGENCY_RESTORE"):
            self.assertEqual(
                scalar(self.s, f"select count(*) from events where kind='{kind}'"), 1
            )

    def test_failed_reset_in_process(self):
        previous = self.kill()
        with (
            patch("practice.emergency.os.replace", side_effect=OSError()),
            self.assertRaises(emergency.Blocked),
        ):
            risk.command(self.s, "RESET", ticket=previous["ticket"])
        self.assertEqual(scalar(self.s, "select mode from control"), "KILL")
        self.assertFalse(self.s.gate.status()["persisted"])
        self.assertTrue(self.s.gate.status()["blocked"])
        self.assertTrue(self.s.gate.status()["recorded"])

    def test_blocked_writer_and_failed_publication(self):
        with self.s.tx(), patch("practice.emergency.os.replace", side_effect=OSError()):
            e = self.kill()
            self.assertTrue(e["blocked"] and not e["recorded"] and not e["persisted"])
        self.child("s=Ledger(path);s.recover();assert s.gate.status()['blocked']")
        self.assertEqual(scalar(self.s, "select mode from control"), "KILL")

    def test_rollback_of_old_clear_never_rearms(self):
        old = self.s.gate.path.read_bytes()
        self.kill()
        self.s.gate.path.write_bytes(old)
        self.assertFalse(self.s.gate.inspect()["persisted"])
        self.child("s=Ledger(path);s.recover();assert s.gate.status()['blocked']")
        self.assertEqual(scalar(self.s, "select mode from control"), "KILL")

    def test_new_kill_during_reset(self):
        old = self.kill()
        reset = self.s.gate.reset

        def interrupt(*args):
            self.kill()
            reset(*args)

        with (
            patch.object(self.s.gate, "reset", interrupt),
            self.assertRaises(emergency.Blocked),
        ):
            risk.command(self.s, "RESET", ticket=old["ticket"])
        self.assertEqual(scalar(self.s, "select mode from control"), "KILL")
        self.assertTrue(self.s.gate.status()["blocked"])


class HTTPS(unittest.TestCase):
    def test_writer_busy_auth_rebind_reset(self):
        with disposable() as (runtime, b, password):
            s = runtime.server.store
            self.assertEqual(b.request("/emergency")[0], 401)
            self.assertEqual(b.login(password)[0], 303)

            def post(action, **kwargs):
                return b.request("/control", dict(action=action, **kwargs))

            self.assertEqual(post("RUN", epoch=0)[0], 200)
            with s.tx():
                self.assertEqual(
                    b.request(
                        "/control", {"action": "KILL"}, **{"X-CSRF-Token": "bad"}
                    )[0],
                    403,
                )
                self.assertFalse(s.gate.status()["blocked"])
                t = time.monotonic()
                code, body, _ = post("KILL")
                self.assertLess(time.monotonic() - t, 1)
                self.assertEqual(code, 200)
                e = json.loads(body)["emergency"]
                self.assertTrue(e["persisted"] and not e["recorded"])
                runtime.repair.set()
                runtime.tick()
                self.assertEqual(runtime.server.generation, 2)
                self.assertTrue(
                    json.loads(b.request("/emergency")[1])["emergency"]["blocked"]
                )
                self.assertEqual(json.loads(b.request("/state")[1])["mode"], "KILL")
            runtime.tick()
            self.assertTrue(s.gate.status()["recorded"])
            self.assertEqual(post("RESET")[0], 400)
            new = json.loads(post("KILL")[1])["emergency"]
            self.assertEqual(post("RESET", ticket=e["ticket"])[0], 400)
            self.assertEqual(post("RESET", ticket=new["ticket"])[0], 200)
            self.assertEqual(scalar(s, "select mode from control"), "STOP")
            self.assertEqual(post("RUN", epoch=1)[0], 400)
            self.assertEqual(post("RUN")[0], 400)

    def test_https_without_accounting_database(self):
        with disposable() as (runtime, b, password):
            s = runtime.server.store
            self.assertEqual(b.login(password)[0], 303)
            with patch.object(s, "connect", side_effect=sqlite3.OperationalError()):
                csrf = json.loads(b.request("/emergency")[1])["csrf"]
                self.assertEqual(b.csrf, csrf)
                self.assertEqual(b.request("/control", dict(action="KILL"))[0], 200)
                e = json.loads(b.request("/emergency")[1])["emergency"]
                self.assertTrue(e["blocked"] and e["persisted"] and not e["recorded"])
            runtime.tick()
            self.assertTrue(s.gate.status()["recorded"])

    def test_storage_failure(self):
        with disposable() as (runtime, b, password):
            s = runtime.server.store
            self.assertEqual(b.login(password)[0], 303)
            with patch("practice.emergency.os.replace", side_effect=OSError()):
                code, body, _ = b.request("/control", dict(action="KILL"))
            self.assertEqual(code, 503)
            e = json.loads(body)["emergency"]
            self.assertTrue(e["blocked"] and e["recorded"] and not e["persisted"])
            self.assertEqual(
                b.request("/control", dict(action="RESET", ticket=e["ticket"]))[0], 400
            )
            self.assertEqual(scalar(s, "select mode from control"), "KILL")
            self.assertEqual(b.request("/control", dict(action="KILL"))[0], 200)
            self.assertTrue(s.gate.status()["persisted"])
