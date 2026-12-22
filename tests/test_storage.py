"""Storage and C1 recovery on disposable profiles only."""

import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch

from practice import access, maintenance, risk, storage as st, web
from practice.ledger import Ledger, event
from tests.test_server import Browser
from tools import c2_reintegrate as recovery


class Storage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / st.DB
        self.s = Ledger(self.path)
        self.cfg = dict(st.policy(self.root), generations=3)
        self.base = self.root / "backups"

    def backup(self):
        r = st.check(self.root, "backup", self.cfg)
        self.assertEqual(r["status"], "OK", r)
        gen = self.base / r["generation"]
        self.assertEqual(st.manifest(gen)["sha256"], r["sha256"])
        self.assertEqual(gen.stat().st_mode & 0o777, 0o700)
        for name in [st.DB, "manifest.json"]:
            self.assertEqual((gen / name).stat().st_mode & 0o777, 0o600)
        return gen

    def test_snapshot_under_writer_and_kill(self):
        with self.s.tx() as db:
            event(db, "PENDING", "test")
            gen = self.backup()
            r = risk.command(self.s, "KILL")
            self.assertTrue(r["blocked"] and r["persisted"] and not r["recorded"])
        with closing(st.read_db(gen / st.DB)) as db:
            self.assertFalse(
                db.execute("select * from events where kind='PENDING'").fetchone()
            )
        self.assertTrue(self.s.reconcile_emergency()["recorded"])
        # Test only: simulate a stale SQLite file returning under a newer C1.
        shutil.copyfile(gen / st.DB, self.path)
        self.assertTrue(Ledger(self.path).gate.inspect()["blocked"])

    def test_rotation_and_tampered_generation(self):
        first = self.backup()
        second = self.backup()
        with (second / st.DB).open("r+b") as f:
            f.write(b"bad")
        self.backup()
        self.backup()
        self.assertTrue(first.is_dir())
        self.backup()
        self.assertFalse(first.exists())
        self.assertTrue(second.exists())
        self.assertEqual(len(list(self.base.glob("*/manifest.json"))), 4)

    def test_capacity_no_rotation(self):
        gen = self.backup()
        with patch.object(
            shutil, "disk_usage", return_value=shutil._ntuple_diskusage(10, 9, 1)
        ):
            with self.assertRaises(st.Capacity):
                st.publish(self.root, self.cfg)
        st.manifest(gen)
        self.backup()
        self.assertFalse(list(self.base.glob(".pending-*")))

    def test_publication_interrupted(self):
        gen = self.backup()
        with patch.object(os, "rename", side_effect=OSError("interrupted")):
            r = st.execute(self.root, "backup", self.cfg)
        self.assertEqual(r["status"], "IO")
        self.assertFalse(r["source"])
        self.assertTrue(list(self.base.glob(".pending-*")))
        st.manifest(gen)
        self.backup()
        self.assertFalse(list(self.base.glob(".pending-*")))

    def test_block_before_ddl(self):
        good = self.backup()
        with self.path.open("r+b") as f:
            f.write(bytes.fromhex("1703030013") + bytes(19))
        before = st.digest(self.path)
        with self.assertRaisesRegex(RuntimeError, "CORRUPT"):
            maintenance.before(self.root)
        self.assertEqual(before, st.digest(self.path))
        self.assertTrue(maintenance.blocked(self.root))
        self.assertTrue(self.s.gate.inspect()["blocked"])
        self.assertEqual(st.check(self.root, "backup", self.cfg)["status"], "CORRUPT")
        st.manifest(good)

    def test_no_empty_restart(self):
        self.path.rename(self.root / "missing")
        with self.assertRaisesRegex(RuntimeError, "UNSAFE"):
            maintenance.before(self.root)
        self.assertFalse(self.path.exists())

    def test_integrity_and_foreign_key(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("pragma foreign_keys=off")
            db.execute("insert into receipts values('missing','[]')")
        self.assertEqual(st.check(self.root, "quick", self.cfg)["status"], "UNSAFE")
        self.assertEqual(st.check(self.root, "backup", self.cfg)["status"], "UNSAFE")

    def test_alert_independent_of_accounting(self):
        password = "fixture-secret-local-only"
        ca = access.provision(self.root, password)
        rt = web.Runtime(web.start_server(self.root, 0))
        self.addCleanup(rt.close, "test")
        b = Browser(ca, rt.address[1])
        self.assertEqual(b.login(password)[0], 303)
        monitor = rt.server.store.monitor
        monitor.record("full", dict(status="CORRUPT", source=True))
        rt.tick()
        self.assertEqual(b.request("/state")[0], 503)
        code, body, _ = b.request("/emergency")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["storage"]["blocked"], "CORRUPT")
        self.assertEqual(b.request("/control", dict(action="KILL"))[0], 200)
        self.assertEqual(b.request("/control", dict(action="RESET"))[0], 400)

    def test_busy_timeout_and_fatal(self):
        m = maintenance.Monitor(self.root, self.s, self.cfg)
        m.record("header", dict(status="BUSY", source=True))
        m.record("full", dict(status="TIMEOUT", source=True))
        m.record("full", dict(status="OK", source=True))
        self.assertFalse(m.tripped.is_set())
        with self.assertRaises(sqlite3.DatabaseError):
            with self.s.tx() as db:
                event(db, "NO", "rollback")
                m.trip("IO")
        with closing(st.read_db(self.path)) as db:
            self.assertFalse(
                db.execute("select 1 from events where kind='NO'").fetchone()
            )
        self.assertTrue(m.tripped.is_set())
        self.assertTrue(self.s.gate.inspect()["persisted"])

    def test_invalid_policy(self):
        (self.root / "storage.json").write_text('{"generations":1}')
        with self.assertRaises(ValueError):
            maintenance.before(self.root)

    def test_migration_legacy_copy(self):
        stage = self.root / "stage"
        stage.mkdir()
        copy = stage / st.DB
        shutil.copyfile(self.path, copy)
        with closing(sqlite3.connect(copy)) as db, db:
            db.execute("drop table emergency_guard")
            db.execute("update control set mode='PAUSE'")
            tables = {k: recovery.rows(db, k) for k in st.TABLES - {"control"}}
            config = db.execute("select config from control").fetchone()
        before = st.digest(self.path)
        with patch.dict(recovery.COUNTS, events=0):
            post = recovery.migrate(stage, (tables, config))
        self.assertEqual(st.digest(self.path), before)
        self.assertEqual(st.digest(copy), post)
        self.assertEqual(st.inspect(copy)["mode"], "KILL")
        self.assertTrue(Ledger(copy).gate.inspect()["blocked"])

    def test_transition_stops_at_failed_rename(self):
        stage = self.root / "stage"
        stage.mkdir()
        s = Ledger(stage / st.DB)
        risk.command(s, "KILL")
        dest = self.root / "legacy"
        dest.mkdir()
        (dest / "disabled").touch()
        original = dest / st.DB
        original.write_bytes(b"synthetic damaged header")
        post = st.digest(stage / st.DB)
        with (
            patch.object(recovery, "ORIGINAL", st.digest(original)),
            patch.object(os, "replace", side_effect=OSError("cut")),
        ):
            with self.assertRaisesRegex(OSError, "cut"):
                recovery.publish(dest, stage, post)
        self.assertTrue(maintenance.blocked(dest))
        self.assertEqual(original.read_bytes(), b"synthetic damaged header")
        self.assertTrue((dest / recovery.MARKERS[0]).is_file())
        with self.assertRaises(RuntimeError):
            maintenance.before(dest)

    def test_transition_success_and_no_second_install(self):
        stage = self.root / "stage"
        stage.mkdir()
        s = Ledger(stage / st.DB)
        risk.command(s, "KILL")
        dest = self.root / "legacy"
        dest.mkdir()
        (dest / "disabled").touch()
        original = dest / st.DB
        original.write_bytes(b"synthetic damaged header")
        post = st.digest(stage / st.DB)
        with patch.object(recovery, "ORIGINAL", st.digest(original)):
            recovery.publish(dest, stage, post)
        self.assertTrue((dest / "disabled").exists())
        self.assertFalse(maintenance.blocked(dest))
        self.assertTrue(Ledger(original).gate.inspect()["blocked"])
        self.assertEqual(st.inspect(original)["mode"], "KILL")

    def test_periodic_header_and_real_sqlite_failure(self):
        # Only this disposable database. No connection open during damage.
        m = maintenance.Monitor(self.root, self.s, self.cfg)
        with self.path.open("r+b") as f:
            f.write(b"wrong")
        before = st.digest(self.path)
        m.due["header"] = 0
        m.tick()
        self.assertIsNotNone(m.process)
        m.process.wait(timeout=8)
        m.tick()
        self.assertEqual(m.report["blocked"], "CORRUPT")
        with self.assertRaises(sqlite3.DatabaseError):
            with self.s.tx():
                pass
        self.assertEqual(st.digest(self.path), before)
        self.assertTrue(self.s.gate.inspect()["persisted"])

    def test_direct_detection_before_timer(self):
        m = maintenance.Monitor(self.root, self.s, self.cfg)
        with self.path.open("r+b") as f:
            f.write(b"wrong")
        with self.assertRaises(sqlite3.DatabaseError):
            with self.s.tx() as db:
                db.execute("select mode from control")
        self.assertTrue(m.report["blocked"].startswith("CORRUPT"))
        self.assertTrue(self.s.gate.inspect()["persisted"])

    def test_marker_survives_restart_with_failed_backup(self):
        self.s.stop_admissions("test")
        old = self.s.gate.inspect()["incident"]
        with patch.object(st, "snapshot", side_effect=OSError(28, "no space")):
            self.assertEqual(
                st.execute(self.root, "backup", self.cfg)["status"], "FULL"
            )
        maintenance.before(self.root)
        self.assertEqual(Ledger(self.path).gate.inspect()["incident"], old)

    def test_corrupt_start_does_not_replace_prior_kill(self):
        from practice import emergency

        self.s.stop_admissions("KILL anterior")
        marker = self.s.gate.path.read_bytes()
        with self.path.open("r+b") as f:
            f.write(bytes(24))
        with patch.object(emergency, "shared", return_value=emergency.Gate(self.path)):
            with self.assertRaises(RuntimeError):
                maintenance.before(self.root)
        self.assertEqual(marker, self.s.gate.path.read_bytes())

    def test_failed_engine_retries_history_after_writer(self):
        import threading
        from practice.engine import Engine
        from concurrent.futures import ThreadPoolExecutor

        e = Engine(self.s)
        first = threading.Event()
        original = self.s.stop_admissions

        def observed(*args):
            state = original(*args)
            first.set()
            return state

        with (
            patch.object(e, "cycle", side_effect=RuntimeError("fixture")),
            patch.object(self.s, "stop_admissions", observed),
            ThreadPoolExecutor(1) as t,
        ):
            with self.s.tx():
                job = t.submit(e.loop, threading.Event(), threading.Event())
                self.assertTrue(first.wait(2))
                self.assertTrue(self.s.gate.status()["blocked"])
                self.assertFalse(self.s.gate.status()["recorded"])
            job.result(timeout=3)
        self.assertTrue(self.s.gate.status()["recorded"])
