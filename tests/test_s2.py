"""S2 offline regressions, always in a newly created directory."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from decimal import Decimal
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from practice import engine, forensic, ledger, maintenance, risk, storage, transactions
from tests.samples import m, depth, gamma

CANARY = "PASSWORD_PRIVATE_C2_S2_TEST_VALUE"
ROOT = Path(__file__).resolve().parents[1]


def fault(code, name=None):
    exc = sqlite3.OperationalError(CANARY)
    if code is not None:
        exc.sqlite_errorcode = code
        exc.sqlite_errorname = name or "SQLITE_BUSY"
    return exc


def until(condition, seconds=3):
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("condition not observed")
        time.sleep(0.005)


def records(root, stream="worker"):
    events = records(root, "critical") if stream == "worker" else []
    for path in root.glob(f"s2-{stream}.jsonl*"):
        assert path.stat().st_mode & 0o777 == 0o600
        data = path.read_bytes()
        assert CANARY.encode() not in data
        for line in data.splitlines():
            assert len(line) <= forensic.MAX_LINE
            events.append(json.loads(line))
    return sorted(events, key=lambda e: e["mono_ns"])


class Profile(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root / storage.DB
        self.s = ledger.Ledger(self.path)
        self.audit = self.s.audit
        self.audit.start()
        self.addCleanup(self.audit.stop)
        self.monitor = maintenance.Monitor(self.root, self.s, storage.policy(self.root))
        self.addCleanup(self.monitor.drain)

    def rows(self, event):
        self.audit.stop()
        return [e for e in records(self.root) if e["event"] == event]

    def verify(self):
        return storage.inspect(self.path)

    def scalar(self, sql):
        with closing(storage.read_db(self.path)) as c:
            return c.execute(sql).fetchone()[0]


class Admission(Profile):
    def test_writer_released_once(self):
        before = []
        seen = threading.Event()
        original = self.audit.emit

        def logged(event, **fields):
            if event == "admission_retry":
                seen.set()
            original(event, **fields)

        def attempt():
            with self.s.tx() as c:
                self.assertEqual(c.execute("pragma busy_timeout").fetchone()[0], 5000)
                self.assertEqual(c.execute("pragma foreign_keys").fetchone()[0], 1)
                before.append(1)
                ledger.event(c, "FIXTURE", "one")

        with patch.object(self.audit, "emit", logged), ThreadPoolExecutor(1) as pool:
            with closing(self.s.connect()) as blocker:
                blocker.execute("begin immediate")
                job = pool.submit(attempt)
                self.assertTrue(seen.wait(2))
                blocker.rollback()
            job.result(3)
        self.assertEqual(before, [1])
        self.assertEqual(
            self.scalar("select count(*) from events where kind='FIXTURE'"), 1
        )
        (row,) = self.rows("admitted")
        self.assertEqual(row["busy_codes"], [5])
        self.assertGreaterEqual(row["attempts"], 2)
        self.assertGreater(row["busy_call_ms"], 0)
        self.assertFalse(self.s.gate.status()["blocked"])

    def test_fifo_and_expired_waiter(self):
        seen = []

        def write(i, timeout=2):
            with self.s.tx(timeout=timeout):
                seen.append(i)

        with ThreadPoolExecutor(4) as pool:
            with self.s.tx():
                first = pool.submit(write, 1)
                until(lambda: len(self.s.writers.waiters) == 1)
                abandoned = pool.submit(write, 2, 0.06)
                with self.assertRaises(transactions.AdmissionTimeout):
                    abandoned.result(2)
                last = pool.submit(write, 3)
                until(lambda: len(self.s.writers.waiters) == 2)
            first.result(3)
            last.result(3)
        self.assertEqual(seen, [1, 3])
        self.assertFalse(self.s.writers.waiters)

    def test_cancel_during_kill_bypasses_queue(self):
        with ThreadPoolExecutor(3) as pool:
            with self.s.tx():
                tasks = [pool.submit(risk.command, self.s, "RUN") for _ in range(2)]
                until(lambda: len(self.s.writers.waiters) == 2)
                t = time.monotonic()
                state = risk.command(self.s, "KILL")
                self.assertLess(time.monotonic() - t, 1)
                self.assertTrue(state["blocked"] and state["persisted"])
                self.assertFalse(state["recorded"])
                for f in tasks:
                    with self.assertRaises(transactions.Cancelled):
                        f.result(1)
            self.assertTrue(self.s.reconcile_emergency()["recorded"])
        self.assertEqual(self.verify()["mode"], "KILL")
        self.assertEqual(
            self.scalar("select count(*) from events where kind='KILL'"), 1
        )
        self.assertEqual(len(self.rows("admission_cancelled")), 2)

    def test_shutdown_cancels_admission_without_new_kill(self):
        done = threading.Event()
        e = engine.Engine(self.s)

        def cycle():
            with self.s.tx():
                self.fail("cancelled writer admitted")

        with patch.object(e, "cycle", cycle), ThreadPoolExecutor(1) as pool:
            with self.s.tx():
                f = pool.submit(e.loop, threading.Event(), done)
                until(lambda: bool(self.s.writers.waiters))
                done.set()
                f.result(timeout=2)
        self.assertFalse(self.s.gate.status()["blocked"])
        self.assertEqual(e.shutdown_step, "done")

    def test_contention_exhaustion_and_reconcile(self):
        e = engine.Engine(self.s)

        def cycle():
            with self.s.tx(timeout=0.30):
                self.fail("body ran")

        with self.s.tx(), patch.object(e, "cycle", cycle):
            t = time.monotonic()
            e.loop(threading.Event(), threading.Event())
            elapsed = time.monotonic() - t
            self.assertLess(elapsed, 2)
            state = self.s.gate.status()
            self.assertTrue(state["blocked"] and state["persisted"])
            self.assertFalse(state["recorded"])
        self.assertTrue(self.s.reconcile_emergency()["recorded"])
        self.assertTrue(ledger.Ledger(self.path).gate.status()["blocked"])
        (row,) = self.rows("engine_error")
        self.assertEqual(row["errors"][0]["extended"], 5)
        self.assertEqual(row["incident"], forensic.tag(state["incident"]))
        self.assertNotIn(state["incident"], str(records(self.root)))
        (failure,) = self.rows("tx_error")
        holder = failure["local_writer"]
        self.assertLess(holder["since_ns"], failure["observed_ns"])
        self.assertNotEqual(holder["tx"], failure["tx"])
        self.assertIsNone(self.s.writers.active)
        self.assertEqual(
            self.scalar("select count(*) from events where kind='FAIL_SAFE'"), 1
        )

    def test_exact_code_and_phase(self):
        original = ledger.Connection.execute
        # Separate databases so a permanent error cannot clear an earlier trip.
        for code, expected in [
            (5, 2),
            (261, 2),
            (1, 1),
            (6, 1),
            (8, 1),
            (9, 1),
            (10, 1),
            (11, 1),
            (13, 1),
            (14, 1),
            (26, 1),
            (517, 1),
            (773, 1),
            (None, 1),
            (9999, 1),
        ]:
            with self.subTest(code=code):
                root = self.root / str(code)
                root.mkdir()
                s = ledger.Ledger(root / storage.DB)
                monitor = maintenance.Monitor(root, s, storage.policy(root))
                s.audit.start()
                seen = []

                def execute(db, sql, *args):
                    if sql == "begin immediate":
                        seen.append(sql)
                        if len(seen) == 1:
                            raise fault(
                                code, "SQLITE_BUSY_RECOVERY" if code == 261 else None
                            )
                    return original(db, sql, *args)

                try:
                    with patch.object(ledger.Connection, "execute", execute):
                        if expected == 2:
                            with s.tx() as db:
                                ledger.event(db, "ADMITTED", "once")
                        else:
                            with self.assertRaises(sqlite3.OperationalError), s.tx():
                                self.fail("ran body")
                finally:
                    s.audit.stop()
                self.assertEqual(len(seen), expected)
                self.assertEqual(
                    monitor.tripped.is_set(), code in (8, 10, 11, 13, 14, 26)
                )
                self.assertEqual(s.gate.status()["blocked"], expected == 1)
                event = next(x for x in records(root) if "errors" in x)
                info = event["errors"][0]
                self.assertEqual((info["extended"], event["phase"]), (code, "begin"))
                self.assertEqual(info["primary"], code & 255 if code else None)
                if code == 261:
                    self.assertEqual(info["sqlite_errorname"], "SQLITE_BUSY_RECOVERY")
                self.assertTrue(info["frames"])
                self.assertTrue(
                    all(event[k] for k in ("pid", "thread", "utc", "mono_ns"))
                )
                self.assertEqual(storage.inspect(s.path)["mode"], "STOP")

    def test_true_busy_snapshot_never_replays(self):
        calls = []
        with self.assertRaises(sqlite3.OperationalError) as err:
            with self.s.tx(False) as stale:
                stale.execute("select mode from control").fetchone()
                with self.s.tx() as writer:
                    ledger.event(writer, "ONCE", "valid")
                calls.append(1)
                ledger.event(stale, "FORBIDDEN", "stale promotion")
        self.assertEqual(err.exception.sqlite_errorcode, 517)
        self.assertEqual(calls, [1])
        self.assertTrue(self.s.gate.status()["persisted"])
        self.assertEqual(
            self.scalar("select count(*) from events where kind='FORBIDDEN'"), 0
        )
        self.assertEqual(self.rows("tx_error")[0]["phase"], "body")

    def test_no_retry_open_or_body(self):
        calls = []
        with patch.object(self.s, "connect", side_effect=fault(5)) as connect:
            with self.assertRaises(sqlite3.OperationalError), self.s.tx():
                self.fail()
        self.assertEqual(connect.call_count, 1)
        with self.assertRaises(sqlite3.OperationalError), self.s.tx() as db:
            calls.append(1)
            ledger.event(db, "NO", "rollback")
            raise fault(5)
        self.assertEqual(calls, [1])
        self.assertEqual(self.scalar("select count(*) from events where kind='NO'"), 0)
        self.assertEqual(
            [r["phase"] for r in self.rows("tx_error")], ["connect", "body"]
        )


class Outcomes(Profile):
    def test_commit_after_success_is_not_replayed(self):
        risk.command(self.s, "RUN")
        intent = ledger.Intent(m, "UP", "11", ledger.UNIT, Decimal(".51"), 350, 1)
        oid = self.s.reserve(intent, 350)
        self.s.ack(oid)
        commit = ledger.Connection.commit
        calls = []

        def uncertain(db):
            calls.append(True)
            commit(db)
            raise fault(5)

        with patch.object(ledger.Connection, "commit", uncertain):
            with self.assertRaises(sqlite3.OperationalError):
                self.s.match(oid, depth(), 350)
        self.assertEqual(calls, [True])
        self.assertTrue(self.s.gate.status()["persisted"])
        restarted = ledger.Ledger(self.path)
        restarted.recover()
        restarted.recover()
        self.assertEqual(self.verify()["mode"], "KILL")
        for t in ("orders", "receipts", "fills"):
            self.assertEqual(self.scalar("select count(*) from " + t), 1)
        (row,) = self.rows("tx_error")
        self.assertEqual(
            (row["phase"], row["result"], row["active"]), ("commit", "uncertain", False)
        )
        self.assertIn("ledger.match", row["operation"])

    def test_commit_before_effect_is_not_replayed(self):
        with patch.object(ledger.Connection, "commit", side_effect=fault(5)) as commit:
            with self.assertRaises(sqlite3.OperationalError), self.s.tx() as db:
                ledger.event(db, "NO", "rollback")
        self.assertEqual(commit.call_count, 1)
        self.assertEqual(self.scalar("select count(*) from events where kind='NO'"), 0)
        self.assertTrue(self.s.gate.status()["blocked"])
        self.assertIs(self.rows("tx_error")[0]["active"], True)

    def test_original_plus_rollback_and_close(self):
        close = ledger.Connection.close
        original = fault(1, "SQLITE_ERROR")

        def failed_close(db):
            close(db)
            raise OSError(28, CANARY)

        with (
            patch.object(
                ledger.Connection, "rollback", side_effect=fault(6, "SQLITE_LOCKED")
            ) as rb,
            patch.object(ledger.Connection, "close", failed_close),
            self.assertRaises(sqlite3.OperationalError) as caught,
        ):
            with self.s.tx() as db:
                ledger.event(db, "NO", "rollback")
                raise original
        self.assertIs(caught.exception, original)
        self.assertEqual(rb.call_count, 1)
        self.assertEqual(self.scalar("select count(*) from events where kind='NO'"), 0)
        (first,) = self.rows("tx_error")
        rb, cl = self.rows("cleanup_error")
        self.assertEqual(first["tx"], rb["tx"])
        self.assertEqual(cl["tx"], rb["tx"])
        self.assertEqual(
            [r["phase"] for r in (first, rb, cl)], ["body", "rollback", "close"]
        )
        self.assertEqual(rb["errors"][0]["extended"], 6)
        self.assertEqual(cl["errors"][0]["errno"], 28)
        self.assertEqual(cl["errors"][1]["error_id"], first["errors"][0]["error_id"])
        self.assertTrue(self.s.gate.status()["persisted"])

    def test_rollback_failure_forbids_retry(self):
        original = ledger.Connection.execute
        calls = []

        def busy(db, sql, *args):
            if sql.startswith("select 1 from sqlite_schema"):
                calls.append(1)
                raise fault(261, "SQLITE_BUSY_RECOVERY")
            return original(db, sql, *args)

        with (
            patch.object(ledger.Connection, "execute", busy),
            patch.object(
                ledger.Connection, "rollback", side_effect=RuntimeError(CANARY)
            ) as rb,
            self.assertRaises(sqlite3.OperationalError) as caught,
            self.s.tx(False),
        ):
            self.fail("unusable snapshot")
        self.assertEqual(caught.exception.sqlite_errorcode, 261)
        self.assertEqual(rb.call_count, 1)
        self.assertEqual(calls, [1])
        self.assertTrue(self.s.gate.status()["blocked"])
        self.assertEqual(self.rows("cleanup_error")[0]["phase"], "rollback")

    def test_inconclusive_rollback_stops_retry(self):
        original = ledger.Connection.execute
        calls = []

        def busy(db, sql, *args):
            if sql.startswith("select 1 from sqlite_schema"):
                calls.append(1)
                raise fault(261, "SQLITE_BUSY_RECOVERY")
            return original(db, sql, *args)

        with (
            patch.object(ledger.Connection, "execute", busy),
            patch.object(ledger.Connection, "rollback", return_value=None),
            self.assertRaises(sqlite3.OperationalError) as caught,
            self.s.tx(False),
        ):
            self.fail("unconfirmed rollback")
        self.assertEqual(caught.exception.sqlite_errorcode, 261)
        self.assertEqual(calls, [1])
        self.assertTrue(self.s.gate.status()["persisted"])
        self.assertTrue(self.rows("cleanup_error")[0]["active"])

    def test_close_after_commit_records_committed(self):
        close = ledger.Connection.close

        def bad(db):
            close(db)
            raise RuntimeError(CANARY)

        with patch.object(ledger.Connection, "close", bad):
            with self.assertRaises(RuntimeError), self.s.tx() as db:
                ledger.event(db, "ONCE", "done")
        self.assertEqual(
            self.scalar("select count(*) from events where kind='ONCE'"), 1
        )
        self.assertTrue(self.s.gate.status()["blocked"])
        self.assertEqual(self.rows("cleanup_error")[0]["result"], "committed")

    def test_open_configuration_secondary_close(self):
        close = ledger.Connection.close
        original = fault(9, "SQLITE_INTERRUPT")

        def bad(db):
            close(db)
            raise RuntimeError(CANARY)

        with (
            patch.object(ledger.Connection, "close", bad),
            patch.object(ledger.Connection, "execute", side_effect=original),
        ):
            with self.assertRaises(sqlite3.OperationalError) as caught, self.s.tx():
                self.fail()
        self.assertIs(caught.exception, original)
        self.assertEqual(self.rows("cleanup_error")[0]["phase"], "connect_close")
        self.assertEqual(self.rows("tx_error")[0]["phase"], "connect")


class Producers(Profile):
    def test_label_submission_preserves_cooldown(self):
        e = engine.Engine(self.s)
        risk.command(self.s, "PAUSE")
        with self.s.tx() as db:
            db.execute(
                "insert into forecasts values(?,?,?,?,?,?,?,?,?,?)",
                (
                    m.cid,
                    0,
                    "fixture",
                    json.dumps(ledger.asdict(m), default=str),
                    "btc",
                    300,
                    350,
                    0,
                    ".095",
                    "{}",
                ),
            )
        with (
            patch.object(e, "scan"),
            patch.object(e, "observe"),
            patch.object(e, "label") as label,
            patch("time.time", return_value=610) as clock,
        ):
            for now, count in ((610, 1), (626, 1), (670, 2)):
                clock.return_value = now
                e.cycle()
                self.assertEqual(label.call_count, count)
                label.assert_called_with(m)

    def run_veto(self, method, cause, fail_logging):
        e = engine.Engine(self.s)
        risk.command(self.s, "PAUSE")

        def simulated():
            e.scan("btc", "PAUSE", risk.config({}), 1)
            self.fail("veto did not escape")

        def secondary(*_):
            if fail_logging:
                raise fault(5)
            self.fail("a database failure reached the veto writer")

        with (
            patch.object(e, "cycle", simulated),
            patch.object(e.lab, "process") as lab,
            patch.object(e.lab, "challenge") as challenge,
            patch.object(engine, "event", secondary),
            patch.object(
                engine, "get", return_value=gamma() | {"outcomePrices": [".5", ".5"]}
            ),
            patch.object(
                engine,
                "book",
                lambda market, side: depth(side, 50 if side == "UP" else 51),
            ),
            patch("time.time", return_value=350),
        ):
            handler = lab if method == "LAB_VETO" else challenge
            handler.side_effect = cause
            e.loop(threading.Event(), threading.Event())
            handler.assert_called_once()
        self.assertEqual(self.verify()["mode"], "KILL")
        self.assertEqual(
            self.scalar("select count(*) from events where kind='FAIL_SAFE'"), 1
        )
        (error,) = self.rows("engine_error")
        self.assertEqual(error["role"], "engine")
        self.assertEqual(error["cycle"], 1)
        if fail_logging:
            (veto,) = self.rows("veto")
            self.assertEqual(veto["phase"], method)
            self.assertEqual(error["errors"][0]["extended"], 5)
            self.assertEqual(
                error["errors"][1]["error_id"], veto["errors"][0]["error_id"]
            )
        else:
            self.assertFalse(self.rows("veto"))
            self.assertEqual(error["errors"][0]["extended"], 1)

    def test_lab_veto_handler(self):
        self.run_veto("LAB_VETO", ValueError(CANARY), True)

    def test_f6_veto_handler(self):
        self.run_veto("F6_VETO", ValueError(CANARY), True)

    def test_lab_sql_does_not_become_veto(self):
        self.run_veto("LAB_VETO", fault(1, "SQLITE_ERROR"), False)

    def test_f6_sql_does_not_become_veto(self):
        self.run_veto("F6_VETO", fault(1, "SQLITE_ERROR"), False)

    def test_producer_fails_before_previous_future(self):
        risk.command(self.s, "SAVE", dict(risk.DEFAULT, assets=["btc", "eth"]))
        risk.command(self.s, "PAUSE")
        e = engine.Engine(self.s)
        e.next_reference = dict(btc=float("inf"), eth=float("inf"))
        slow, release = threading.Event(), threading.Event()

        def work(asset, *_):
            if asset == "btc":
                slow.set()
                if not release.wait(4):
                    raise AssertionError("not released")
            else:
                assert slow.wait(2)
                raise fault(9, "SQLITE_INTERRUPT")

        with (
            patch.object(e, "scan", work),
            patch.object(e.lab.hub, "configure"),
            ThreadPoolExecutor(1) as pool,
        ):
            job = pool.submit(e.loop, threading.Event(), threading.Event())
            try:
                until(lambda: self.s.gate.status()["persisted"])
                until(
                    lambda: any(r["event"] == "task_error" for r in records(self.root))
                )
                self.assertFalse(job.done())
                self.assertFalse(
                    any(r["event"] == "engine_error" for r in records(self.root))
                )
            finally:
                release.set()
            job.result(3)
        (first,) = self.rows("task_error")
        (delivery,) = self.rows("future_error")
        (last,) = self.rows("engine_error")
        self.assertLessEqual(first["submitted_ns"], first["started_ns"])
        self.assertLessEqual(first["started_ns"], first["observed_ns"])
        self.assertLessEqual(first["observed_ns"], first["mono_ns"])
        self.assertLess(first["mono_ns"], delivery["mono_ns"])
        self.assertLess(delivery["mono_ns"], last["mono_ns"])
        self.assertEqual(delivery["submitted"], 2)
        self.assertEqual(
            delivery["errors"][0]["error_id"], last["errors"][0]["error_id"]
        )
        self.assertNotEqual(first["thread"], last["thread"])
        self.assertEqual(first["errors"][0]["error_id"], last["errors"][0]["error_id"])
        self.assertEqual(first["incident"], last["incident"])
        self.assertEqual(first["task"], 2)

    def test_reconcile_secondary(self):
        e = engine.Engine(self.s)
        with (
            patch.object(e, "cycle", side_effect=fault(9, "SQLITE_INTERRUPT")),
            patch.object(
                self.s, "reconcile_emergency", side_effect=RuntimeError(CANARY)
            ),
        ):
            e.loop(threading.Event(), threading.Event())
        self.assertTrue(self.s.gate.status()["persisted"])
        self.assertTrue(self.s.reconcile_emergency()["recorded"])
        self.assertEqual(self.rows("engine_error")[0]["errors"][0]["extended"], 9)
        self.assertTrue(self.rows("reconcile_error"))


class Journal(Profile):
    def test_producer_stamp_precedes_publication_and_clock_step(self):
        old = {"job": 101, "kind": "full"}
        self.audit.aux = old
        trip = self.s.gate.trip
        civil = [1800000000000000000]

        def switch(*args):
            self.audit.aux = {"job": 102, "kind": "backup"}
            civil[0] -= 10**9
            return trip(*args)

        with (
            patch.object(self.s.gate, "trip", switch),
            patch("time.time_ns", side_effect=lambda: civil[0]),
            self.assertRaises(sqlite3.OperationalError),
            self.s.tx(),
        ):
            raise fault(1, "SQLITE_ERROR")
        (tx,) = self.rows("tx_error")
        self.assertEqual(tx["observed_aux"], old)
        self.assertEqual(tx["aux"]["job"], 102)
        self.assertGreater(tx["observed_utc_ns"], civil[0])
        self.assertLessEqual(tx["observed_ns"], tx["mono_ns"])

    def test_failed_event_construction_keeps_root_and_fail_safe(self):
        original = fault(9, "SQLITE_INTERRUPT")
        with patch.object(forensic, "describe", side_effect=ValueError(CANARY)):
            with self.assertRaises(sqlite3.OperationalError) as raised, self.s.tx():
                raise original
        self.assertIs(raised.exception, original)
        self.assertTrue(self.s.gate.status()["persisted"])
        self.assertGreater(self.audit.failed, 0)

    def test_enospc_does_not_prevent_kill_or_mask_cause(self):
        e = engine.Engine(self.s)
        with (
            patch.object(forensic, "_append", side_effect=OSError(28, CANARY)),
            patch.object(e, "cycle", side_effect=fault(9, "SQLITE_INTERRUPT")),
        ):
            e.loop(threading.Event(), threading.Event())
            stats = self.audit.stop()
        self.assertGreater(stats["failed"], 0)
        self.assertEqual(stats["written"], 0)
        self.assertTrue(self.s.gate.status()["persisted"])
        self.assertEqual(self.verify()["mode"], "KILL")

    def test_stalled_writer_and_urgent_reservation(self):
        wait, release = threading.Event(), threading.Event()
        write = forensic._append

        def stalled(*args):
            if not wait.is_set():
                wait.set()
                self.assertTrue(release.wait(5))
            write(*args)

        with patch.object(forensic, "_append", stalled):
            try:
                self.audit.emit("first")
                self.assertTrue(wait.wait(2))
                for i in range(forensic.NORMAL + 9):
                    self.audit.emit("sample", i=i)
                e = engine.Engine(self.s)
                with patch.object(e, "cycle", side_effect=fault(9)):
                    e.loop(threading.Event(), threading.Event())
                self.assertTrue(self.s.gate.status()["persisted"])
                self.assertGreaterEqual(self.audit.stats()["dropped"], 9)
                self.assertLessEqual(
                    self.audit.stats()["queued"], forensic.NORMAL + forensic.CRITICAL
                )
            finally:
                release.set()
            self.audit.stop()
        self.assertEqual(self.rows("engine_error")[0]["errors"][0]["extended"], 9)

    def test_rotation_and_private_files(self):
        journal = forensic.Recorder(self.root, helper=True)
        with patch.object(forensic, "MAX_FILE", 2048):
            for i in range(100):
                journal.emit("sample", i=i, error=fault(5, CANARY))
        files = list(self.root.glob("s2-helper.jsonl*"))
        self.assertEqual(len(files), forensic.FILES)
        self.assertTrue(all(f.stat().st_size <= 2048 for f in files))
        self.assertEqual(journal.written, 100)
        self.assertEqual(records(self.root, "helper")[-1]["i"], 99)

    def test_torn_tail_cannot_absorb_next_critical_event(self):
        journal = forensic.Recorder(self.root, helper=True)
        write = os.write
        with patch.object(
            forensic.os, "write", side_effect=lambda fd, b: write(fd, b[:13])
        ):
            journal.emit("partial", critical=True)
        path = self.root / "s2-helper.jsonl"
        fragment = path.read_bytes()
        self.assertEqual(len(fragment), 13)
        journal.emit(
            "survived", critical=True, error=fault(261, "SQLITE_BUSY_RECOVERY")
        )
        partial, complete = path.read_bytes().splitlines()
        self.assertEqual(partial, fragment)
        self.assertEqual(json.loads(complete)["errors"][0]["extended"], 261)
        self.assertEqual(
            (journal.fragments, journal.failed, journal.written), (1, 1, 1)
        )
        self.assertNotIn(CANARY.encode(), path.read_bytes())

    def test_symlink_and_permissions_fail_safe(self):
        path = self.root / "s2-worker.jsonl"
        other = self.root / "unrelated"
        other.write_bytes(b"original")
        path.symlink_to(other)
        self.audit.emit("probe")
        until(lambda: self.audit.failed > 0)
        path.unlink()
        path.write_bytes(b"unchanged")
        path.chmod(0o644)
        self.audit.emit("probe")
        self.audit.stop()
        self.assertEqual(other.read_bytes(), b"original")
        self.assertEqual(path.read_bytes(), b"unchanged")
        self.assertEqual(self.audit.failed, 2)

    def test_bad_diagnostic_field_and_cyclic_cause(self):
        self.audit.emit("malformed", invalid=object())
        exc = fault(5, CANARY)
        exc.__cause__ = exc
        self.audit.emit("available", error=exc)
        (event,) = self.rows("available")
        self.assertIsNone(event["errors"][0]["sqlite_errorname"])
        self.assertEqual(len(event["errors"]), 1)
        self.assertEqual(self.audit.failed, 1)

    def test_trace_limit(self):
        exc = ValueError(CANARY)
        for i in range(100):
            child = RuntimeError(CANARY)
            child.__cause__ = exc
            exc = child
        self.audit.emit("bounded", error=exc)
        (row,) = self.rows("bounded")
        self.assertEqual(len(row["errors"]), 5)
        self.assertTrue(row["chain_truncated"])


class Maintenance(Profile):
    def test_helper_close_does_not_downgrade_corruption(self):
        class FailedClose(sqlite3.Connection):
            def close(self):
                super().close()
                raise sqlite3.OperationalError(CANARY)

        def open_reader(path):
            return sqlite3.connect(
                path.as_uri() + "?mode=ro", uri=True, factory=FailedClose
            )

        journal = forensic.Recorder(self.root, helper=True)
        for exc, expected in [
            (storage.Damage(CANARY), "CORRUPT"),
            (fault(5), "UNSAFE"),
        ]:
            with (
                patch.object(storage, "_child", journal),
                patch.object(storage, "read_db", open_reader),
                patch.object(storage, "verify", side_effect=exc),
            ):
                result = storage.execute(self.root, "full", self.monitor.cfg)
            self.assertEqual(result["status"], expected)
            self.assertTrue(result["source"])
            errors = [
                e
                for e in records(self.root, "helper")
                if e["phase"] in ("primary_error", "cleanup_error")
            ]
            first, second = errors[-2:]
            self.assertEqual(
                first["errors"][0]["error_id"], second["errors"][1]["error_id"]
            )
            self.assertEqual(second["errors"][0]["type"], "OperationalError")
        self.monitor.record("full", result)
        self.assertTrue(self.monitor.tripped.is_set())
        self.assertTrue(self.s.gate.status()["persisted"])
        self.assertTrue(maintenance.blocked(self.root))

    def test_read_only_idle_no_snapshot_and_release_under_pressure(self):
        m = self.monitor
        m.cfg["wal_mib"] = 8
        m.next_anchor = 0
        m.maintain_wal(time.monotonic())
        self.assertFalse(m.anchor.in_transaction)
        with self.assertRaises(sqlite3.OperationalError):
            m.anchor.execute("update control set mode='STOP'")
        with self.s.tx() as db:
            db.execute("insert into events values(null,1,'PAD',zeroblob(9437184))")
        self.assertEqual(
            m.anchor.execute("select count(*) from events where kind='PAD'").fetchone()[
                0
            ],
            1,
        )
        self.assertFalse(m.anchor.in_transaction)
        wal = Path(str(self.path) + "-wal")
        self.assertGreater(wal.stat().st_size, 8 * storage.MIB)
        m.maintain_wal(time.monotonic() + 3)
        self.assertIsNone(m.anchor)
        with self.s.tx() as db:
            ledger.event(db, "AFTER", "release")
        self.assertLess(storage.size(wal), 8 * storage.MIB)
        m.maintain_wal(time.monotonic() + 6)
        self.assertIsNotNone(m.anchor)
        self.assertEqual(self.verify()["mode"], "STOP")

    def test_helper_phases_and_real_backup(self):
        m = self.monitor
        m.next_anchor = m.due["backup"] = 0
        m.tick()
        job = m.process.s2_job
        m.process.wait(10)
        m.tick()
        self.assertEqual(m.report["backup"]["status"], "OK")
        m.drain()
        self.assertIsNone(m.anchor)
        m.finish(Mock())
        events = records(self.root, "helper")
        fields = [e["phase"] for e in events if e["aux"] == job]
        for phase in (
            "start",
            "source_open",
            "source_snapshot",
            "copy",
            "source_released",
            "verify_copy",
            "hash",
            "publish",
            "sealed",
            "rotated",
            "finished",
        ):
            self.assertIn(phase, fields)
        self.assertLess(
            fields.index("source_snapshot"), fields.index("source_released")
        )
        self.assertEqual(events[-1]["aux"]["scope"], "exit")
        worker = self.rows("collected")
        self.assertEqual(worker[0]["aux"], job)
        self.assertEqual([e["rc"] for e in worker], [0, 0])
        self.assertTrue(all(e["timeout_origin"] is None for e in worker))

    def test_timeout_sources_distinguished(self):
        m = self.monitor
        child = [sys.executable, "-I", "-B", "-S", "-c"]
        for body, timeout in [
            ('print(\'{"status":"TIMEOUT"}\')', 3),
            ("import time; time.sleep(30)", 0.1),
        ]:
            m.process = subprocess.Popen(
                child + [body], stdout=subprocess.PIPE, close_fds=True
            )
            p = m.process
            self.assertEqual(m.collect(timeout, "drain")["status"], "TIMEOUT")
            self.assertIsNotNone(p.poll())
        self.assertEqual(
            [e["timeout_origin"] for e in self.rows("collected")], ["child", "parent"]
        )

    def test_real_crash_c1_plus_uncommitted_wal(self):
        # A different interpreter, a distinct profile and an abrupt exit
        # before COMMIT. The marker has already been synced.
        code = """
import sys, os
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from practice import ledger, maintenance, storage
path = Path(sys.argv[2])
s = ledger.Ledger(path)
m = maintenance.Monitor(path.parent, s, storage.policy(path.parent))
m.next_anchor = 0
m.maintain_wal(0)
with s.tx() as c:
    ledger.event(c, "UNCOMMITTED", "x")
    state = s.stop_admissions("test")
    assert state["persisted"] and not state["recorded"]
    os._exit(46)
"""
        proc = subprocess.run(
            [sys.executable, "-I", "-B", "-S", "-c", code, str(ROOT), str(self.path)],
            timeout=10,
        )
        self.assertEqual(proc.returncode, 46)
        maintenance.before(self.root)
        restarted = ledger.Ledger(self.path)
        restarted.recover()
        self.assertTrue(restarted.gate.status()["blocked"])
        self.assertEqual(self.verify()["mode"], "KILL")
        self.assertEqual(
            self.scalar("select count(*) from events where kind='UNCOMMITTED'"), 0
        )
        self.assertEqual(
            self.scalar("select count(*) from events where kind='KILL'"), 1
        )

    def test_failed_helper_journal_does_not_skip_backup(self):
        # Diagnostics cannot redirect data or impede C2's individual checks.
        f = self.root / "s2-helper.jsonl"
        f.symlink_to(self.root / "not-a-log")
        r = storage.check(self.root, "backup", self.monitor.cfg)
        self.assertEqual(r["status"], "OK")
        self.assertGreater(r["diagnostic_failures"], 0)
        self.assertFalse((self.root / "not-a-log").exists())
        self.assertEqual(self.verify()["mode"], "STOP")


class Offline(unittest.TestCase):
    def test_automatic_kill_is_explicit_and_only_detached_copies_are_read(self):
        from tools.c2_stopped import summary

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / ".poly-practice"
            root.mkdir(mode=0o700)
            path = root / storage.DB
            s = ledger.Ledger(path)
            for name in ("supervisor.lock", "worker.lock", "disabled"):
                (root / name).touch()
            with self.assertRaises(ValueError):
                summary(root, fail_safe=True)  # CLEAR is never acceptable.
            state = s.stop_admissions("fixture", "FAIL_SAFE")
            self.assertTrue(state["recorded"] and state["persisted"])
            with self.assertRaises(ValueError):
                summary(root)  # default still requires the administrative marker

            def hashes():
                return {p.name: storage.digest(p) for p in root.iterdir()}

            initial = hashes()
            report = Path(folder) / "manifest.json"
            for args in (("before", initial[storage.DB]), ("after",)):
                subprocess.run(
                    [
                        sys.executable,
                        "-I",
                        "-S",
                        "-B",
                        str(ROOT / "tools/c2_stopped.py"),
                        "--expect-fail-safe",
                        *args,
                        str(report),
                    ],
                    env=dict(os.environ, HOME=folder),
                    capture_output=True,
                    timeout=10,
                    check=True,
                )
            self.assertEqual(hashes(), initial)
            self.assertEqual(
                json.loads(report.read_text()), summary(root, fail_safe=True)
            )
            with s.tx() as db:
                db.execute("update emergency_guard set last_stop=null")
            with self.assertRaises(ValueError):
                summary(root, fail_safe=True)


class Supervisor(unittest.TestCase):
    def test_real_busy_technical_restart_and_voluntary_stop(self):
        """The writer belongs to this test, not the service. Never use the phone profile."""
        import secrets
        import shutil
        import socket

        from practice import access
        from tests.android_compat import omit_link
        from tests.test_server import Browser
        from tests.test_shutdown import configure, seed, audited

        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            root = home / ".poly-practice"
            work = home / "copy"
            shutil.copytree(
                ROOT / "practice",
                work / "practice",
                ignore=shutil.ignore_patterns("__pycache__"),
            )
            for name in ("service.py", "server.sh", "run.py"):
                shutil.copyfile(ROOT / name, work / name)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            configure(work, port, "dns")
            omit_link(work)
            pw = secrets.token_urlsafe(24)
            ca = access.provision(root, pw)
            b = Browser(ca, port)
            path = seed(root, "PAUSE", False)
            expected = audited(path, "PAUSE")
            env = dict(
                os.environ,
                HOME=folder,
                PATH=str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"],
            )

            def cli(action):
                return subprocess.run(
                    ["bash", "server.sh", action],
                    cwd=work,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=50,
                )

            def logs():
                return (root / "service.log").read_text()

            def produced():
                return any(r["event"] == "tx_error" for r in records(root))

            def warm():
                # Let initial scan and reference finish. The next cycle has
                # one producer, making a driver timeout (not a queue race)
                # the deterministic event under test.
                with closing(storage.read_db(path)) as db:
                    return db.execute(
                        "select exists(select 1 from decisions) and "
                        "exists(select 1 from events where kind='UNDERLYING')"
                    ).fetchone()[0]

            try:
                self.assertEqual(cli("start").returncode, 0)
                until(lambda: "LISTENER_START" in logs(), 15)
                self.assertEqual(b.login(pw)[0], 303)
                self.assertEqual(json.loads(b.request("/state")[1])["mode"], "PAUSE")
                until(warm, 10)
                with closing(sqlite3.connect(path, isolation_level=None)) as writer:
                    writer.execute("begin immediate")
                    until(produced, 20)
                    # Quarantine was not triggered. The independent marker was.
                    state = ledger.emergency.shared(path).inspect()
                    self.assertTrue(state["persisted"] and state["blocked"])
                    writer.rollback()
                until(lambda: logs().count("LISTENER_START") == 2, 25)
                self.assertEqual(json.loads(b.request("/state")[1])["mode"], "KILL")
                self.assertIn("TECHNICAL_RESTART code=1", logs())
                self.assertTrue((home / "dns").is_file())
            finally:
                stopped = cli("stop")
            self.assertEqual(stopped.returncode, 0)
            self.assertEqual(logs().count("STORAGE_EXIT OK"), 2)
            self.assertIn("VOLUNTARY_STOP code=0", logs())
            self.assertNotIn("SHUTDOWN_TIMEOUT", logs())
            self.assertNotIn("S2_DEGRADED", logs())
            self.assertEqual(expected, audited(path, "KILL"))
            events = records(root)
            first = next(x for x in events if x["event"] == "tx_error")
            self.assertEqual(first["phase"], "begin")
            self.assertEqual(first["errors"][0]["extended"], 5)
            self.assertEqual(first["errors"][0]["sqlite_errorname"], "SQLITE_BUSY")
            self.assertGreater(first["attempts"], 1)
            worker = next(x for x in events if x["event"] == "engine_error")
            self.assertEqual(first["incident"], worker["incident"])
            last = next(x for x in events if x["event"] == "runtime_failure")
            self.assertEqual(last["errors"][0]["type"], "RuntimeError")
            self.assertLess(worker["mono_ns"], last["mono_ns"])
            restarted = [x for x in events if x["event"] == "runtime_start"][-1]
            self.assertNotEqual(first["pid"], restarted["pid"])
            self.assertEqual(first["incident"], restarted["incident"])
            self.assertNotIn(pw, str(events))
            self.assertNotIn(b.cookie, str(events))
            self.assertNotIn(b.csrf, str(events))
            with closing(storage.read_db(path)) as db:
                self.assertEqual(
                    db.execute(
                        "select count(*) from events where kind='FAIL_SAFE'"
                    ).fetchone()[0],
                    1,
                )
