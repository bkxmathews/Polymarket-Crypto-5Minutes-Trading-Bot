"""S3 contract tests. No network provider or installed profile."""

from contextlib import closing
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from practice import custody, health, lifecycle, readiness as r, supervision
from practice import storage, transport
from practice.access import Access

INSTANCE = "a" * 32
IDENTITY = [1, INSTANCE, 3, 23]


def accepted():
    watch = r.Attempt(100, 60)
    for state in r.STATES[1:]:
        watch.step((state, 0, 0), 101)
        if state == "ENGINE_ARMED":
            watch.grant(101)
    return watch


def sample():
    return dict(
        identity=IDENTITY,
        pid=23,
        mode="KILL",
        generation=1,
        ms=2,
        auth=True,
        guard_ok=True,
        storage_ok=True,
        cycles=1,
        completed_us=101000000,
        cycle_mode="KILL",
        engine_alive=True,
        beats={"engine": {"state": "COMPLETED", "age": 0.8}},
    )


class Wire(unittest.TestCase):
    def setUp(self):
        self.a, self.b = socket.socketpair()
        self.addCleanup(self.a.close)
        self.addCleanup(self.b.close)
        self.channel = r.Channel(self.a, *IDENTITY[1:], 10)

    def test_fragmentation_coalescing_eof(self):
        frame = json.dumps(IDENTITY + [1, 11000000, "PREFLIGHT", 0, 0]).encode() + b"\n"
        frame2 = json.dumps(IDENTITY + [2, 11000001, "VM", 1, 0]).encode() + b"\n"
        self.b.sendall(frame[:13])
        self.assertFalse(self.channel.read())
        self.b.sendall(frame[13:] + frame2)
        with patch.object(r, "now", return_value=12):
            self.assertEqual(self.channel.read(), [("PREFLIGHT", 0, 0), ("VM", 1, 0)])
        self.b.close()
        with self.assertRaises(EOFError):
            self.channel.read()

    def test_spoof_time_replay_and_truncation(self):
        f = IDENTITY + [1, 11000000, "PREFLIGHT", 0, 0]
        for index, value in enumerate(
            (True, "b" * 32, 2, 24, 4, 12000001, None, False, -1)
        ):
            forged = f.copy()
            forged[index] = value
            with self.subTest(index=index), self.assertRaises(r.ProtocolError):
                self.channel._parse(json.dumps(forged).encode(), 12)
        for stamp in (100, 10999999):
            with self.assertRaises(r.ProtocolError):
                self.channel._parse(
                    json.dumps(IDENTITY + [1, stamp, "VM", 1, 0]).encode(), 17
                )
        for raw in (b"\xff", b"{", b"[]", b"A" * 513, b"NaN", b'{"0":"DRAIN"}'):
            with self.assertRaises(r.ProtocolError):
                self.channel._parse(raw, 12)
        packet = json.dumps(f).encode()
        self.channel._parse(packet, 12)
        with self.assertRaises(r.ProtocolError):
            self.channel._parse(packet, 12)

    def test_overlong_fragment(self):
        self.b.sendall(b"a" * r.FRAME)
        with self.assertRaises(r.ProtocolError):
            self.channel.read()

    def test_bounded_saturated_channel(self):
        self.a.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 2048)
        start = time.monotonic()
        with self.assertRaises(r.ProtocolError):
            for _ in range(100000):
                self.channel.send("VM", 1)
        self.assertLess(time.monotonic() - start, 1)
        self.b.sendall(b"[]\n" * (r.BATCH + 1))
        with self.assertRaises(r.ProtocolError):
            self.channel.read()

    def test_generation_target_and_expiry(self):
        worker = lifecycle.Worker.__new__(lifecycle.Worker)
        with patch.object(lifecycle, "now", return_value=12):
            for packet, expected in (
                ((1, 10), False),
                ((2, 4), False),
                ((2, 11), True),
            ):
                worker.repair = packet
                self.assertEqual(worker.repair_for(2), expected)
                self.assertFalse(worker.repair_for(2))

    def test_invalid_permit_revokes(self):
        with tempfile.TemporaryDirectory() as d:
            w = lifecycle.Worker.__new__(lifecycle.Worker)
            w.root = Path(d)
            w.parent = os.getppid()
            w.channel = Mock()
            w.channel.read.return_value = [("PERMIT", 1, 0)]
            w.phase = "PREFLIGHT"
            w.reason = None
            w.journal = Mock()
            self.assertTrue(w.poll())
            self.assertEqual(w.reason, "IPC_FAILURE")


class Contract(unittest.TestCase):
    def test_no_skipping_no_return(self):
        w = r.Attempt(0, 60)
        for event in (
            "ACCEPTING",
            "ENGINE_ARMED",
            "LISTENER_BOUND",
            "HANDLERS",
            "CYCLE",
            "VM",
        ):
            with self.assertRaises(r.ProtocolError):
                w.step((event, 0, 0), 1)
        w.step(("HANDLERS_READY", 0, 0), 1)
        with self.assertRaises(r.ProtocolError):
            w.step(("HANDLERS_READY", 0, 0), 2)
        with self.assertRaises(r.Expired):
            w.step(("WORKER_LOCKED", 0, 0), 10)

    def test_permit_exactly_once(self):
        w = r.Attempt(0, 60)
        for state in r.STATES[1:-2]:
            w.step((state, 0, 0), 1)
        with self.assertRaises(r.ProtocolError):
            w.step(("LISTENER_BOUND", 0, 0), 1)
        w.grant(1)
        with self.assertRaises(r.ProtocolError):
            w.grant(1)

    def test_progress_never_renews(self):
        for limit in (5, 60, 300):
            w = r.Attempt(100, limit)
            for s in r.STATES[1:4]:
                w.step((s, 0, 0), 101)
            until = 101 + limit + 3
            for i in range(1, limit + 3):
                w.step(("VM", i, 0), 101 + i)
                self.assertEqual(w.deadline, until)
            with self.assertRaises(r.ProtocolError):
                w.step(("VM", i, 0), until - 0.05)
            with self.assertRaises(r.Expired):
                w.step(("VM", 99999999, 0), until)

    def test_absolute_limit_and_independent_budgets(self):
        for limit in (5, 60, 300):
            w = r.Attempt(0, limit)
            for state in r.STATES[1:]:
                instant = w.deadline - 0.001
                w.step((state, 0, 0), instant)
                if state == "ENGINE_ARMED":
                    w.grant(instant)
                self.assertLessEqual(w.deadline, 2 * limit + 48 + 10 + 17)
            with self.assertRaises(r.Expired):
                w.check(2 * limit + 48 + 10 + 17)
        for bad in (4, 301, True, 999, 0):
            with self.assertRaises(r.ProtocolError):
                r.Attempt(100, bad)

    def test_half_open_boundaries_and_distinct_budgets(self):
        # Real monotonic times on either side are exercised by startup_lab.
        # Here a deterministic clock can also hit exact equality.
        def boundary(w, expected):
            self.assertAlmostEqual(w.deadline, expected)
            w.check(expected - 0.000001)
            for delay in (0, 0.000001):
                with self.assertRaises(r.Expired):
                    w.check(expected + delay)

        self.assertEqual(r.AUTH_LIMIT, 3 * health.CHECK + health.TIMEOUT)
        self.assertEqual(r.JOIN_LIMIT, health.CHECK + health.TIMEOUT)
        for t in (5, 60, 300):
            w = r.Attempt(0, t)
            when = 1
            for name in r.STATES[1:]:
                w.step((name, 0, 0), when)
                if name == "ENGINE_ARMED":
                    w.grant(when)
                if name == "LISTENER_BOUND":
                    boundary(w, 11)
                    when = 10
            boundary(w, 27)
            w.awaiting_cycle(26.999999)
            boundary(w, 100)
            w.step(("CYCLE", 1, 99999999), 99.999999)
            boundary(w, 106.999999)
            w.step(("CYCLE", 2, 102000000), 102)
            boundary(w, 106.999999)
            self.assertEqual(w.end, 2 * t + 155)

    def test_absolute_ceiling_is_reachable_but_never_extended(self):
        for t in (5, 60, 300):
            w = r.Attempt(0, t)
            for name in r.STATES[1:]:
                clock = w.deadline - 0.0001
                w.step((name, 0, 0), clock)
                if name == "ENGINE_ARMED":
                    w.grant(clock)
            w.awaiting_cycle(w.deadline - 0.0001)
            clock = w.deadline - 0.0001
            w.step(("CYCLE", 1, int(clock * 1e6)), clock)
            self.assertLessEqual(w.deadline, w.end)
            self.assertLess(w.end - w.deadline, 0.001)
            w.check(w.end - 0.001)
            for at in (w.end, w.end + 0.000001):
                with self.assertRaises(r.Expired):
                    w.check(at)

    def test_ip_loss_cannot_create_new_time(self):
        w = accepted()
        w.link(False, 110)
        self.assertEqual(w.deadline, 191)
        w.link(True, 150)
        self.assertEqual(w.deadline, 158)
        w.link(False, 157)
        w.link(True, 190.9)
        self.assertEqual(w.deadline, 191)
        with self.assertRaises(r.Expired):
            w.link(False, 191)
        w = accepted()
        w.awaiting_cycle(110)
        for i in range(111, 191):
            w.link(bool(i % 2), i)
            self.assertEqual(w.deadline, 191)
        with self.assertRaises(r.Expired):
            w.step(("CYCLE", 1, 191000000), 191)

    def test_starting_is_not_evidence(self):
        report = sample()
        self.assertEqual(r.proof(report, IDENTITY, 1, 90), "OK")
        for changes, cause in (
            (dict(auth=False), "AUTH"),
            (dict(guard_ok=False), "C1"),
            (dict(storage_ok=False), "STORAGE"),
            (dict(cycles=0), "ENGINE"),
            (dict(cycle_mode="STARTING"), "ENGINE"),
            (dict(engine_alive=False), "STALLED"),
            (dict(beats={"engine": {"state": "STARTING", "age": 0}}), "ENGINE"),
        ):
            self.assertEqual(r.proof(dict(report, **changes), IDENTITY, 1, 90), cause)

    def test_report_strict(self):
        for changes in (
            dict(pid=2),
            dict(pid=23.0),
            dict(identity=[1, INSTANCE, 2, 23]),
            dict(identity=None),
            dict(mode="STARTING"),
            dict(generation=2),
            dict(cycles=False),
            dict(generation=True),
            dict(beats={}),
            *(
                dict(beats={"engine": dict(age=age, state="COMPLETED")})
                for age in (True, None, -3, float("nan"), float("inf"), "1")
            ),
        ):
            with self.assertRaises(r.ProtocolError):
                r.proof(dict(sample(), **changes), IDENTITY, 1, 90)

    def test_repeated_and_impossible_cycles(self):
        w = accepted()
        for count, stamp in ((1, 100999999), (2, 101000005)):
            with self.assertRaises(r.ProtocolError):
                w.step(("CYCLE", count, stamp), 102)
        w.step(("CYCLE", 1, 101000000), 102)
        for count, stamp in (
            (0, 101000000),
            (1, 101500000),
            (2, 99000000),
            (2, 101000000),
            (2, 103000000),
            (99999, 101500000),
        ):
            with self.assertRaises(r.ProtocolError):
                w.step(("CYCLE", count, stamp), 102)
        for generation in (1, 0, 3, 99999):
            with self.assertRaises(r.ProtocolError):
                w.step(("LISTENER", generation, 0), 102)

    def test_monotonic_fallback_and_wall_adjustment(self):
        with (
            patch.object(r, "BOOT_CLOCK", None),
            patch("time.monotonic", return_value=3.0),
            patch("time.time", side_effect=AssertionError),
        ):
            self.assertEqual(r.now(), 3)
        with (
            patch.object(r, "BOOT_CLOCK", 7),
            patch("time.clock_gettime_ns", return_value=191000000000),
        ):
            self.assertEqual(r.now(), 191)

    def monitor(self):
        child = SimpleNamespace(pid=23, poll=lambda: None)
        wire = Mock(identity=IDENTITY)
        wire.read.return_value = []
        probe = Mock(address="127.0.0.1")
        probe.check.return_value = sample()
        m = supervision.Monitor(child, wire, 100, 60, probe, Mock(), Mock(), Mock())
        m.watch = accepted()
        return m

    def test_starting_may_wait_for_first_cycle_once_without_becoming_ready(self):
        m = self.monitor()
        m.probe.check.return_value = dict(
            sample(),
            cycles=0,
            completed_us=0,
            cycle_mode="STARTING",
            beats={"engine": {"state": "STARTING", "age": 1}},
        )
        with patch.object(health, "local_ip", return_value=True):
            for clock in (102, 119, 126, 190):
                with patch.object(supervision, "now", return_value=clock):
                    m.observe(lambda: False)
                self.assertEqual(m.watch.deadline, 101 + health.STALL)
                self.assertFalse(m.watch.ready)
                self.assertEqual(m.previous, "WAIT_ENGINE")
            m.watch.step(("LISTENER", 2, 0), 190)
            self.assertEqual(m.watch.deadline, 101 + health.STALL)
            with self.assertRaises(r.Expired):
                m.deadlines(191)

    def test_invalid_starting_cannot_obtain_cycle_allowance(self):
        for overrides in (
            dict(auth=False),
            dict(engine_alive=False),
            dict(storage_ok=False),
            dict(guard_ok=False),
            dict(cycles=1),
        ):
            m = self.monitor()
            first = dict(
                sample(),
                cycles=0,
                completed_us=0,
                cycle_mode="STARTING",
                beats={"engine": {"state": "STARTING", "age": 1}},
            )
            m.probe.check.return_value = dict(first, **overrides)
            with (
                patch.object(health, "local_ip", return_value=True),
                patch.object(supervision, "now", return_value=102),
            ):
                m.observe(lambda: False)
            self.assertEqual(m.watch.deadline, 118)
            self.assertFalse(m.watch.first_cycle_pending)
            self.assertFalse(m.watch.ready)

    def test_cli_cycle_floor_and_time(self):
        event = {"verified": [1, 101000000]}
        self.assertTrue(r.consistent_cycle(event, sample(), 102))
        self.assertTrue(
            r.consistent_cycle(
                event, dict(sample(), cycles=2, completed_us=101900000), 102
            )
        )
        for change in (
            dict(completed_us=100999999),
            dict(cycles=2),
            dict(completed_us=101000001),
            dict(cycles=2, completed_us=102000001),
            dict(cycles=42, completed_us=102000000),
        ):
            self.assertFalse(r.consistent_cycle(event, dict(sample(), **change), 102))
        self.assertFalse(r.consistent_cycle({}, sample(), 102))
        self.assertFalse(r.consistent_cycle(event, sample(), 101 + health.STALL))

    def test_must_have_both_proofs(self):
        m = self.monitor()
        with (
            patch.object(supervision, "now", return_value=102),
            patch.object(health, "local_ip", return_value=True),
        ):
            m.observe(lambda: False)
            self.assertFalse(m.watch.ready)
            m.watch.step(("CYCLE", 1, 101000000), 102)
            m.observe(lambda: False)
            self.assertTrue(m.watch.ready)
            self.assertEqual(m.previous, "OK")

    def test_alternating_ip_and_fresh_but_frozen_engine(self):
        for health_case in (
            "offline",
            "churn",
            "alternating",
            "repeated",
            "writer",
            "old",
        ):
            m = self.monitor()
            m.watch.step(("CYCLE", 1, 101000000), 102)
            m.watch.ready = True
            for k in range(720):
                instant = 102 + 5 * k
                why = m.deadlines(instant)
                if why:
                    break
                m.probe.check.side_effect = None
                if health_case == "alternating" and k % 2:
                    m.probe.check.side_effect = TimeoutError()
                m.probe.check.return_value = dict(
                    sample(),
                    auth=health_case != "writer",
                    generation=0 if health_case == "old" else 1,
                )
                with (
                    patch.object(supervision, "now", return_value=instant),
                    patch.object(
                        health,
                        "local_ip",
                        return_value=health_case != "offline"
                        and not (health_case == "churn" and k % 2),
                    ),
                ):
                    m.observe(lambda: False)
            self.assertTrue(why, health_case)
            self.assertLessEqual(instant, 202)

    def test_healthy_engine_broken_ip_no_indefinite_grace(self):
        m = self.monitor()
        m.watch.ready = True
        for i in range(1, 21):
            at = 105 + i * 5
            m.watch.step(("CYCLE", i, at * 1000000), at)
            why = m.deadlines(at)
            if why:
                break
            with (
                patch.object(supervision, "now", return_value=at),
                patch.object(health, "local_ip", return_value=False),
            ):
                m.observe(lambda: False)
        self.assertEqual(why, "NETWORK")
        self.assertLessEqual(i, 19)
        m.wire.send.assert_not_called()

    def test_operational_stall_and_proof_boundaries(self):
        m = self.monitor()
        w = m.watch
        w.step(("CYCLE", 1, 101000000), 102)
        w.ready = True
        self.assertIsNone(m.deadlines(190.999999))
        self.assertIsNone(m.deadlines(191))
        self.assertEqual(m.previous, "STALLED")
        m.offline = m.no_link = 101
        self.assertIsNone(m.deadlines(200.999999))
        self.assertEqual(m.deadlines(201), "NO_CYCLE")
        self.assertEqual(m.deadlines(201.000001), "NO_CYCLE")
        m = self.monitor()
        w = m.watch
        w.step(("CYCLE", 1, 101000000), 102)
        w.ready = True
        m.last_proof = 102
        for t in range(103, 192):
            w.step(("LISTENER", w.generation + 1, 0), t)
            w.step(("CYCLE", w.cycles + 1, t * 1000000), t)
            self.assertIsNone(m.deadlines(t))
        self.assertIsNone(m.deadlines(191.999999))
        self.assertEqual(m.deadlines(192), "NO_PROOF")
        self.assertEqual(m.deadlines(192.000001), "NO_PROOF")

    def test_deadline_applies_after_slow_probe(self):
        m = self.monitor()
        m.watch.step(("CYCLE", 1, 101000000), 102)
        with (
            patch.object(supervision, "now", side_effect=[117, 119]),
            patch.object(health, "local_ip", return_value=True),
        ):
            with self.assertRaises(r.Expired):
                m.observe(lambda: False)
        self.assertFalse(m.watch.ready)

    def test_no_rebind_wrong_worker_or_bad_auth(self):
        for error in (ValueError(), ConnectionError(403, "probe"), ssl_error()):
            m = self.monitor()
            m.probe.check.side_effect = error
            with (
                patch.object(supervision, "now", return_value=102),
                patch.object(health, "local_ip", return_value=True),
            ):
                for i in range(6):
                    m.observe(lambda: False)
            self.assertFalse(m.watch.ready)
            m.wire.send.assert_not_called()


def ssl_error():
    import ssl

    return ssl.SSLCertVerificationError()


class Ownership(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.log = custody.Journal(self.root, "supervisor", INSTANCE)

    def budget(self):
        return custody.Circuit(self.root, self.log)

    def test_slow_starts_are_not_failures(self):
        for i in range(6):
            with patch.object(custody, "now", return_value=30.0 + i * 31):
                c = self.budget()
                c.reserve()
                c.confirmed()
                c.finish(False, "STOP")
        self.assertFalse(self.budget().marks)

    def test_crash_reservation_and_manual_ack(self):
        for _ in range(5):
            self.budget().reserve()
        c = self.budget()
        self.assertEqual(c.block, "LIMIT")
        with self.assertRaises(r.ProtocolError):
            c.reserve()
        with self.assertRaises(RuntimeError):
            custody.acknowledge(self.root)
        original = self.root / "practice.sqlite.emergency"
        original.write_bytes(b"synthetic")
        custody.disable(self.root)
        custody.acknowledge(self.root)
        self.assertFalse(self.budget().block)
        self.assertTrue((self.root / "disabled").exists())
        self.assertEqual(original.read_bytes(), b"synthetic")

    def test_overlong_failures_backwards_clock_and_reboots(self):
        for i in range(5):
            with (
                patch.object(custody, "now", return_value=1 + 620 * i),
                patch.object(custody, "boot_id", return_value=INSTANCE),
            ):
                c = self.budget()
                c.reserve()
                c.finish(True, "NO_PROOF")
        self.assertEqual(len(c.marks), 1)
        for boot in (None, INSTANCE, "b" * 32):
            with (
                patch.object(custody, "now", return_value=0.5),
                patch.object(custody, "boot_id", return_value=boot),
            ):
                self.assertEqual(self.budget().block, "LIMIT")

    def test_short_lived_ready_does_not_refund_slots(self):
        for i in range(5):
            c = self.budget()
            c.reserve()
            c.confirmed()
            c.finish(True, "EXIT")
        self.assertEqual(self.budget().block, "LIMIT")

    def test_torn_budget_and_private_files(self):
        self.budget().reserve()
        p = self.root / custody.BUDGET
        self.assertEqual(p.stat().st_mode & 0o777, 0o600)
        data = p.read_bytes()
        p.write_bytes(data[:18])
        with self.assertRaises(ValueError):
            self.budget()
        p.write_bytes(data.replace(b"true", b"false"))
        with self.assertRaises(r.ProtocolError):
            self.budget()
        p.write_bytes(data)
        p.chmod(0o644)
        with self.assertRaises(PermissionError):
            self.budget()

    def test_no_disclosure_even_on_secondary_failure(self):
        try:
            raise RuntimeError("s3-synthetic-sensitive")
        except RuntimeError as exc:
            self.log.note("TEST", exc=exc)
            with patch.object(custody.forensic, "_append", side_effect=OSError):
                self.log.note("FAULT", exc=exc)
        self.assertEqual(self.log.lost, 1)
        self.log.note("TEST2")
        path = self.root / "s2-s3-supervisor.jsonl"
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        records = path.read_text()
        self.assertNotIn("s3-synthetic", records)
        self.assertEqual(json.loads(records.splitlines()[-1])["lost"], 1)

    def test_inherited_ofd_fences_beyond_direct_parent(self):
        # Parent closes its descriptor before the child acknowledges. No
        # PID table, signal by saved PID, subreaper or SQLite required.
        path = self.root / custody.FAMILY
        with custody.acquire(path) as lease:
            fd = lease.fileno()
            program = "import sys,os; os.fstat(int(sys.argv[1]));print(1,flush=True);sys.stdin.read()"
            proc = subprocess.Popen(
                [sys.executable, "-I", "-S", "-c", program, str(fd)],
                pass_fds=(fd,),
                stdout=subprocess.PIPE,
                stdin=subprocess.PIPE,
            )
        try:
            self.assertTrue(custody.held(path))
            self.assertEqual(proc.stdout.readline(), b"1\n")
            self.assertTrue(custody.held(path))
        finally:
            proc.communicate(timeout=5)
        self.assertEqual(proc.returncode, 0)
        self.assertFalse(custody.held(path))

    def test_wrong_lease(self):
        with (
            custody.acquire(self.root / "other") as bad,
            custody.acquire(self.root / custody.FAMILY),
        ):
            with self.assertRaises(r.ProtocolError):
                custody.verify_lease(self.root, bad.fileno())

    def test_storage_registration_failure_reaps_handle(self):
        started = []
        popen = subprocess.Popen

        def start(*a, **kw):
            p = popen(*a, **kw)
            started.append(p)
            return p

        with (
            patch.object(storage.subprocess, "Popen", start),
            patch.object(lifecycle, "note", side_effect=OSError),
        ):
            with self.assertRaises(OSError):
                storage.launch(self.root, "header", storage.policy(self.root))
        self.assertIsNotNone(started[0].returncode)

    def test_transport_registration_failure_reaps_handle(self):
        proc = Mock()
        with (
            patch.object(transport.subprocess, "Popen", return_value=proc),
            patch.object(lifecycle, "note", side_effect=OSError),
        ):
            with self.assertRaises(OSError):
                transport.Channel(
                    transport.Broker(self.root), "fixture", dict(max_size=100)
                )
        proc.kill.assert_called_once()
        proc.wait.assert_called_once()

    def test_auth_admission_checks_login_without_mutation(self):
        a = Access.__new__(Access)
        a.path = self.root / "access.sqlite"
        a.config = dict(salt="a" * 32, verifier="b" * 64)
        with closing(sqlite3.connect(a.path)) as db:
            db.executescript(
                "create table sessions(hash,tag,created,expires);create table attempts(ip,at);"
            )
            self.assertTrue(a.available())
            db.execute("begin immediate")
            self.assertFalse(a.available())
            db.rollback()
            self.assertTrue(a.available())
            db.execute("alter table sessions add column incompatible")
            self.assertFalse(a.available())
            db.execute("alter table sessions drop column incompatible")
            self.assertTrue(a.available())
            a.config["verifier"] = "invalid"
            self.assertFalse(a.available())
            self.assertEqual(
                db.execute("select count(*) from attempts").fetchone()[0], 0
            )
            self.assertEqual(
                db.execute("select count(*) from sessions").fetchone()[0], 0
            )
