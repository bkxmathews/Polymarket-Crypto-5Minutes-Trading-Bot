"""Portable S3 integration scenarios. Each HOME and credential is synthetic."""

from contextlib import closing
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import socket
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

from practice import access, custody, engine, health, ledger, readiness, storage
from tests import startup_faults
from tests.test_server import Browser
from tests.test_shutdown import seed, configure
from tools.c2_stopped import summary

BASE = Path(__file__).resolve().parents[1]
AUDIT = {
    "loginwriter": ("loginwriter", 0.0),
    "writer_diagnostic": ("writerlock", 0.0),
    "calibrate0": ("hold", 0.0),
    "hold14": ("hold", 14.0),
    "hold16": ("hold", 16.0),
    "hold26": ("hold", 26.0),
    "hold29": ("hold", 29.0),
    "hold31": ("hold", 31.0),
    "hold42": ("hold", 42.0),
    "hold61": ("hold", 61.0),
    "base0": ("pure", 0.0),
    "pre_term": ("before_term", 14.0),
    "pre_usr": ("before_usr", 19.0),
    "bound": ("bound", 20.0),
    "budget": ("budget", 0.0),
    "cli21": ("cli_check", 21.0),
    "cli6": ("cli_check", 6.0),
    "cli_pre": ("cli_pre", 14.0),
    "engine": ("engine", 10.0),
    "freeze_linux": ("freeze", 0.0),
    "freeze_skip": ("freeze_skip", 0.0),
    "full_timeout61": ("full_timeout", 61.0),
    "offline61": ("ip_after", 61.0),
    "ip_churn": ("ip_churn", 61.0),
    "ip_entry": ("ip_entry", 0.0),
    "noprog": ("noprog", 90.0),
    "oldnonce": ("oldnonce", 0.0),
    "oldpid": ("oldpid", 0.0),
    "paced26": ("paced", 26.0),
    "paced31": ("paced", 31.0),
    "paced51": ("paced", 51.0),
    "supervisor_term": ("sup_term", 6.0),
    "worker_term": ("term_check", 6.0),
    "tls": ("tls", 2.6),
    "authlock": ("authlock", 18.0),
    "stop_body22": ("cli_body", 22.0),
    "stop_body7": ("cli_body", 7.0),
    "keylock": ("keylock", 0.0),
    "pressure5": ("loop", 31.0),
    "control_full44": ("noprobes", 44.0),
    "pragma0": ("pragma", 0.0),
    "pragma14": ("pragma", 14.0),
    "slow_full44": ("pragma", 44.0),
    "body26": ("recover", 26.0),
    "body33": ("recover", 33.0),
    "body48": ("recover", 48.0),
    "writerlock": ("writerlock", 0.0),
    "pair_aux": ("helper", 25.12),
    "pair_worker": ("worker", 25.12),
    "normal53": ("parity", 0.0),
}
EXTRA = {
    **{
        s: (s, 0)
        for s in (
            "orphan",
            "orphan_periodic",
            "orphan_transport",
            "orphan_native",
            "abrupt",
            "double_loss",
            "register",
            "activation_term",
            "thread_int",
            "signal_window",
            "bad_wire",
            "repeat_wire",
            "stale_wire",
            "bad_auth",
            "flood",
            "worker_freeze",
            "fake_engine",
            "cycle_stall",
            "noip",
            "quarantine",
            "missing_bind_ip",
            "return_bind_ip",
            "thread_failure",
            "no_first_cycle",
        )
    },
    "first_21": ("engine", 21),
    "first_89": ("engine", 89),
    "first_91": ("late_cycle", 91),
    "listener_9": ("before_bound", 9),
    "listener_11": ("bound", 11),
    "auth_15_5": ("auth_start", 15.5),
    "auth_18": ("auth_start", 18),
    "body61": ("recover", 61),
    "sup_kill": ("sup_kill", 8),
    **{"cancel_" + s: ("cancel_" + s, 0) for s in readiness.STATES[1:]},
}
CASES = {**AUDIT, **EXTRA}
# No production fault-injection endpoint. Raw pidfd only in the two optional
# Linux-pair trials, after checking the private cwd, ancestry and executable.
PAIR = {"worker", "helper"}
DIRECT = {
    "term_check",
    "sup_term",
    "before_term",
    "signal_window",
    "activation_term",
    "thread_int",
}
STOPS = {"cli_pre", "cli_body", "cli_check"}
LOST = {"orphan", "double_loss", "orphan_periodic", "orphan_native", "orphan_transport"}
DENIED = {"noip", "sup_kill", "quarantine", "keylock", "budget", "missing_bind_ip"}
NO_INJECTION = {
    "pure",
    "keylock",
    "authlock",
    "writerlock",
    "loginwriter",
    "parity",
} | PAIR


def reap():
    statuses = []
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        try:
            pid, rc = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return statuses
        if pid:
            statuses.append([pid, os.waitstatus_to_exitcode(rc)])
        else:
            time.sleep(0.05)
    raise AssertionError("live descendants")


def wait(condition, timeout=15, step=0.03):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        result = condition()
        if result:
            return result
        time.sleep(step)
    raise TimeoutError("synthetic condition")


def rows(path):
    if not path.exists():
        return []
    return [
        json.loads(line)
        for line in path.read_bytes().splitlines(True)
        if line.endswith(b"\n")
    ]


def profile(root):
    password = secrets.token_urlsafe(24)
    ca = access.provision(root, password)
    assert access.Access(root).address == "127.0.0.1"
    path = seed(root, "STOP", False)
    store = ledger.Ledger(path)
    engine.Engine(store)
    with store.tx() as db:
        db.executemany(
            "insert into specialist_samples values(?, 'btc',300,1,'fixture',350,'-',0.5,null,'{}')",
            ((str(i),) for i in range(1231, 7087)),
        )
        db.execute("create table padding(data blob)")
        page = db.execute("pragma page_size").fetchone()[0]
        n = 252817408 // page - db.execute("pragma page_count").fetchone()[0]
        db.execute("insert into padding values(zeroblob(?))", ((n - 1) * (page - 4),))
    check = store.stop_admissions("S3 offline validation", "FAIL_SAFE")
    assert check["blocked"] and check["persisted"] and check["recorded"]
    stream = root / "stream"
    stream.mkdir()
    (stream / "profile").write_text("trade multiplex")
    (stream / "enabled").touch()
    for x in ("disabled", "worker.lock", "supervisor.lock"):
        (root / x).touch()
    return password, ca


def continuity(root):
    # The caller holds a disposable HOME. For a deliberately quarantined
    # profile check a detached snapshot under all original locks. Never remove
    # or bypass a live block, not even for this fault.
    if not (root / storage.BLOCK).exists():
        return summary(root, fail_safe=True)
    from contextlib import ExitStack

    with ExitStack() as stack:
        copy = root.parent / "detached"
        copy.mkdir()
        for n in (
            "supervisor.lock",
            custody.FAMILY,
            "worker.lock",
            storage.DB + ".emergency.lock",
        ):
            stack.enter_context(custody.acquire(root / n))
        for n in (
            "disabled",
            "supervisor.lock",
            "worker.lock",
            storage.DB,
            storage.DB + "-wal",
            storage.DB + "-shm",
            storage.DB + ".emergency",
            storage.DB + ".emergency.lock",
        ):
            if (root / n).exists():
                shutil.copyfile(root / n, copy / n)
        return summary(copy, fail_safe=True)


class Trial:
    def __init__(self, home, label, ws=None):
        self.home, self.root, self.work = (
            home,
            home / ".poly-practice",
            home / "scratch",
        )
        self.label = label
        self.kind, self.delay = CASES[label]
        self.direct = self.kind in DIRECT or self.kind.startswith("cancel_")
        self.start = None
        self.lock = None
        self.log = self.root / "service.log"
        self.trace = home / "trace"
        self.info = dict(
            label=label,
            kind=self.kind,
            delay=self.delay,
            python=sys.version.split()[0],
            sqlite=sqlite3.sqlite_version,
            openssl=ssl.OPENSSL_VERSION,
            cli=[],
            progress=[],
            utc=time.time(),
            actions=[],
            reaped=[],
            platform=sys.platform,
        )
        assert home == Path.home() and not self.root.exists()
        assert shutil.disk_usage(home).free > 2400 * 1048576
        self.password, self.ca = profile(self.root)
        if self.kind == "parity":
            assert ws and (ws / "version.py").is_file()
            stream = self.root / "stream"
            shutil.copytree(
                ws, stream / "websockets", ignore=shutil.ignore_patterns("__pycache__")
            )
            version = subprocess.check_output(
                [
                    sys.executable,
                    "-I",
                    "-S",
                    "-B",
                    "-c",
                    "import sys;sys.path.insert(0,sys.argv[1]);import websockets;print(websockets.__version__)",
                    str(stream),
                ],
                text=True,
            ).strip()
            assert version == "15.0.1"
            self.info["websockets"] = version
        self.before = continuity(self.root)
        self.config = self.hashes()
        self.info["counts"] = {
            k: v[0] for k, v in self.before.items() if isinstance(v, list)
        }
        self.info["policy"] = storage.policy(self.root)
        self.db = self.root / storage.DB
        self.info["size"] = self.db.stat().st_size
        assert abs(self.info["size"] - 252813312) < 65536
        with socket.socket() as sock:
            if self.kind in PAIR:
                # Match HTTPServer so a previous pair's TIME_WAIT does not
                # prevent the preflight bind. A live listener still excludes us.
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("127.0.0.1", 8501 if self.kind in PAIR else 0))
            self.port = sock.getsockname()[1]
        self.work.mkdir()
        (home / "test-owned").touch()
        shutil.copytree(
            BASE / "practice",
            self.work / "practice",
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        for name in ("run.py", "service.py", "server.sh"):
            shutil.copyfile(BASE / name, self.work / name)
        if self.kind not in PAIR:
            configure(self.work, self.port, "kill")
        if self.kind not in NO_INJECTION:
            startup_faults.install(self.work)
            if self.kind == "orphan_transport":
                (self.work / "practice" / "ws_child.py").write_text(
                    "import sys,json,time,pathlib\n"
                    "root=pathlib.Path(json.loads(sys.argv[1])['packages'])\n"
                    "(root/'unowned').touch()\n"
                    "end=time.monotonic()+25\n"
                    "while not (root/'release').exists() and time.monotonic()<end:time.sleep(.01)\n"
                )
        self.info["edited_copy"] = {
            str(f.relative_to(self.work)): storage.digest(f)
            for f in self.work.rglob("*")
            if f.is_file()
            and storage.digest(f) != storage.digest(BASE / f.relative_to(self.work))
        }
        if self.kind in PAIR:
            assert not self.info["edited_copy"]
        steps = 0

        def count():
            nonlocal steps
            steps += 1
            return 0

        with closing(storage.read_db(self.db)) as db:
            db.set_progress_handler(count, 1000)
            assert db.execute("pragma integrity_check").fetchall() == [("ok",)]
        assert steps > 20
        self.info["calibration"] = steps
        self.env = {
            k: os.environ[k]
            for k in (
                "ANDROID_ROOT",
                "ANDROID_DATA",
                "PREFIX",
                "LD_LIBRARY_PATH",
                "LANG",
                "PATH",
            )
            if k in os.environ
        }
        self.env.update(
            HOME=str(home),
            TMPDIR=str(home),
            S3_TEST=self.kind,
            S3_SECONDS=str(self.delay),
            S3_STEPS=str(steps),
        )
        self.env["PATH"] = (
            str(Path(sys.executable).parent) + os.pathsep + self.env["PATH"]
        )
        if self.kind in (
            "freeze_skip",
            "orphan",
            "orphan_periodic",
            "double_loss",
            "orphan_transport",
        ):
            self.env["ANDROID_ROOT"] = "without-subreeper"
        self.zero = time.monotonic()

    def hashes(self):
        return [
            storage.digest(p)
            for p in (self.ca, self.root / "access.json", self.root / "stream/profile")
        ]

    def text(self):
        return self.log.read_text(errors="replace") if self.log.exists() else ""

    def seen(self, name):
        return name in self.text()

    def got(self, name):
        return any(r["event"] == name for r in rows(self.trace))

    def event(self, event, **fields):
        self.info["actions"].append(
            dict(event=event, stamp=time.monotonic_ns(), **fields)
        )

    def run(self, action):
        return subprocess.Popen(
            ["bash", "server.sh", action],
            cwd=self.work,
            env=self.env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

    def collect(self, p, action, timeout=40):
        out, err = p.communicate(timeout=timeout)
        ok = b"HTTPS confirmado" in out or "Prontidão confirmada".encode() in out
        self.info["cli"].append(
            dict(
                action=action,
                rc=p.returncode,
                confirmed=ok,
                stamp=time.monotonic_ns(),
                storage=b"STORAGE_EXIT OK" in out,
            )
        )
        assert not ok or p.returncode == 0
        return p.returncode

    def cli(self, action, timeout=40):
        return self.collect(self.run(action), action, timeout)

    def authenticated(self):
        p = health.Probe(self.root, access.Access(self.root), self.port)
        r = p.check()
        state = custody.read(self.root / custody.STATE)
        assert state["phase"] == "READY_KILL"
        assert r["identity"] == [1, state["instance"], state["attempt"], state["pid"]]
        assert (
            readiness.proof(r, r["identity"], state["generation"], health.STALL) == "OK"
        )
        assert r["mode"] == "KILL"
        b = Browser(self.ca, self.port)
        assert b.request("/health")[0] == 403 and b.request("/state")[0] == 401
        assert b.login(self.password)[0] == 303
        reply, payload, _ = b.request("/emergency")
        em = json.loads(payload)["emergency"]
        assert reply == 200 and em["blocked"] and em["recorded"] and em["persisted"]
        self.event(
            "authenticated", pid=r["pid"], cycles=r["cycles"], gen=r["generation"]
        )
        return b

    def pair(self):
        """Two exact frozen-PID cases, Cloud Linux only. No PID-only signals."""
        for index in range(2):

            def observed():
                snapshots = [
                    r
                    for r in rows(self.root / "s2-helper.jsonl")
                    if r.get("phase") == "inspect_snapshot"
                    and r.get("aux", {}).get("scope") == "startup"
                ]
                return snapshots[index] if len(snapshots) > index else None

            job = wait(observed, 95, 0.001)
            worker = job["ppid"]
            is_aux = self.kind == "helper"
            pid = job["pid"] if is_aux else worker
            exe = "practice/storage.py" if is_aux else "run.py"
            proc = Path("/proc") / str(pid)
            fd = os.pidfd_open(pid)
            try:
                assert (proc / "cwd").resolve() == self.work
                assert os.fsencode(self.work / exe) in (
                    proc / "cmdline"
                ).read_bytes().split(b"\0")
                parent = int((proc / "stat").read_text().split(") ")[-1].split()[1])
                assert parent == (
                    worker
                    if is_aux
                    else int((self.root / "supervisor.lock").read_text())
                )
                signal.pidfd_send_signal(fd, signal.SIGSTOP)
                wait(
                    lambda: (proc / "stat").read_text().split(") ")[-1].startswith("T"),
                    1,
                    0.001,
                )
                self.event("suspended", pid=pid)
                if index == 0:
                    assert self.cli("start") != 0 and self.cli("boot") != 0
                    wait(lambda: self.seen("TECHNICAL_RESTART"), 85)
                    assert not proc.exists()
                    self.event("gone", pid=pid)
                else:
                    time.sleep(self.delay)
            finally:
                try:
                    signal.pidfd_send_signal(fd, signal.SIGCONT)
                    self.event("resumed", pid=pid)
                except ProcessLookupError:
                    pass
                os.close(fd)

    def arrange(self):
        k = self.kind
        if k == "keylock":
            health.key(self.root)
            self.lock = custody.acquire(self.root / "health.key.lock")
        if k == "writerlock":
            self.lock = sqlite3.connect(self.db)
            self.lock.execute("begin immediate")
        assert self.cli("boot") == 0 and not self.seen("SUPERVISOR_START")
        self.start = self.run("start")
        self.started = time.monotonic()
        if k in PAIR:
            self.pair()
        elif k == "writerlock":
            wait(lambda: self.seen("TECHNICAL_RESTART"), 20)
            self.lock.rollback()
            self.lock.close()
            self.lock = None
            self.event("writer_released")
        elif k in ("authlock", "loginwriter"):
            wait(lambda: self.seen("LISTENER_START"))
            a = access.Access(self.root)
            browser = Browser(self.ca, self.port)
            if k == "loginwriter":
                assert browser.login(self.password)[0] == 303
            self.lock = sqlite3.connect(a.path)
            self.lock.execute(
                "begin exclusive" if k == "authlock" else "begin immediate"
            )
            self.event("auth_held")
            wait(lambda: self.seen("WATCH_AUTH"), 10)
            assert self.cli("status") != 0
            assert not health.Probe(self.root, a, self.port).check()["auth"]
            if k == "loginwriter":
                assert browser.request("/state")[0] == 200
                try:
                    rejected = Browser(self.ca, self.port).login(self.password)[0]
                except (OSError, ValueError):
                    rejected = -1
                assert rejected != 303
                self.event("login_denied", code=rejected, previous=200)
            else:
                time.sleep(
                    max(
                        0,
                        self.delay
                        - (time.monotonic_ns() - self.info["actions"][-1]["stamp"])
                        / 1e9,
                    )
                )
            self.lock.rollback()
            self.lock.close()
            self.lock = None
            self.event("auth_released")
        elif k in STOPS or k in ("term_check", "sup_term", "sup_kill"):
            point = (
                "run"
                if k == "cli_pre"
                else "sql_begin"
                if k == "cli_body"
                else "snapshot"
            )
            wait(lambda: self.got(point), 10)
            time.sleep(0.6)
            self.event("stop_requested")
            if k in STOPS:
                self.info["stop"] = self.cli("stop")
            else:
                (self.home / "cut").touch()
        elif k in LOST:
            wait(lambda: self.got("pre_registration"), 20)
            if k == "double_loss":
                wait(lambda: self.got("signal"))
                time.sleep(0.5)
            else:
                wait(lambda: self.seen("BLOCKED_HELPER"))
            assert custody.held(self.root / custody.FAMILY)
            assert self.cli("start") != 0 and self.cli("boot") != 0
            assert self.text().count("WORKER_START") == 1
            self.event("blocked_with_orphan")
            (self.home / "release").touch()
            wait(lambda: not custody.held(self.root / custody.FAMILY))
        elif k in ("oldpid", "oldnonce", "bad_auth", "fake_engine"):
            wait(lambda: self.seen("LISTENER_START"))
            time.sleep(0.4)
            assert self.cli("status") != 0
        elif (
            k
            in (
                "paced",
                "hold",
                "engine",
                "ip_after",
                "ip_churn",
                "recover",
                "loop",
                "pragma",
                "bound",
                "before_usr",
            )
            and self.delay >= 8
        ):
            wait(lambda: self.seen("WORKER_START"))
            time.sleep(0.55)
            assert self.start.poll() is None and self.cli("status") != 0

    def attempt(self):
        k = self.kind
        self.arrange()
        rc = self.collect(self.start, "start", 165)
        self.info["start_rc"] = rc
        self.info["start_s"] = round(time.monotonic() - self.started, 4)
        denied = (
            k in DENIED
            or k in STOPS
            or self.direct
            or (k in LOST and k != "orphan_periodic")
        )
        assert (rc != 0) == denied, ("start", self.label, rc)
        if k == "budget":
            assert self.seen("RESTART_LIMIT") and self.text().count("WORKER_START") == 5
            assert self.cli("start") != 0 and self.cli("boot") != 0
            assert custody.read(self.root / custody.BUDGET)["block"] == "LIMIT"
            return
        if k == "sup_kill":
            wait(lambda: not custody.held(self.root / custody.FAMILY))
            assert not self.seen("LISTENER_START")
            (self.home / "cut").unlink()
            assert self.cli("start") == 0
            assert len(custody.read(self.root / custody.BUDGET)["marks"]) == 1
        elif denied or k == "orphan_periodic":
            return
        if k == "loginwriter":
            wait(
                lambda: custody.read(self.root / custody.STATE)["phase"] == "READY_KILL"
            )
        if k == "cycle_stall":
            wait(lambda: self.seen("TECHNICAL_RESTART"), 120)
            # A first worker can emit several WATCH_OK during IP oscillation.
            # Require a fresh proof *after* the actual restart, by attempt 2.
            wait(
                lambda: "WATCH_OK" in self.text().rsplit("TECHNICAL_RESTART", 1)[1], 20
            )
            assert custody.read(self.root / custody.STATE)["attempt"] == 2
        self.authenticated()
        assert self.cli("status") == 0
        if k == "loop":
            for _ in range(4):
                assert self.cli("stop") == 0
                assert self.cli("start", 90) == 0
                self.authenticated()
            b = custody.read(self.root / custody.BUDGET)
            assert not b["marks"] and not b["failures"] and not b["block"]
        if (
            k in PAIR | {"parity", "pure", "engine", "ip_entry"}
            or self.label == "calibrate0"
        ):
            wait(lambda: self.seen("STORAGE_BACKUP OK"), 40)
        if k == "parity":
            for _ in range(9):
                self.event(
                    "probe",
                    ms=health.Probe(
                        self.root, access.Access(self.root), self.port
                    ).check()["ms"],
                )
                time.sleep(5)
            time.sleep(max(0, 53 - (time.monotonic() - self.started)))

    def finish(self):
        (self.home / "release").touch()
        if self.lock:
            self.lock.close()
        if "stop" not in self.info:
            self.info["stop"] = self.cli("stop", 100)
        if self.start and self.start.poll() is None:
            self.start.communicate(timeout=15)
        self.info["reaped"] = reap()
        self.info["elapsed"] = round(time.monotonic() - self.zero, 4)
        self.info["trace"] = rows(self.trace)
        self.info["s3"] = {
            k: rows(self.root / ("s2-s3-" + k + ".jsonl"))
            for k in ("worker", "supervisor", "cli")
        }
        logs = self.text()
        self.info["events"] = [
            line[:240]
            for line in logs.splitlines()
            if len(line.split()) >= 2
            and line[0].isdigit()
            and line.split()[1].startswith(
                (
                    "SUPERVISOR",
                    "WORKER_",
                    "STOP",
                    "STORAGE_",
                    "TECHNICAL",
                    "WATCH_",
                    "LISTENER_",
                    "WAIT_",
                    "CANCEL",
                    "RESTART",
                    "SHUTDOWN",
                    "VOLUNTARY",
                    "HELPER_",
                    "PROCESS_",
                    "BLOCKED_",
                    "SERVER_EXIT",
                )
            )
        ]
        self.info["workers"] = logs.count("WORKER_START")
        self.info["listeners"] = logs.count("LISTENER_START")
        self.info["rebind"] = logs.count("WATCH_REBIND")
        self.info["restarts"] = logs.count("TECHNICAL_RESTART")
        self.info["forced"] = logs.count("STOP_TIMEOUT")
        self.info["full"] = logs.count("STORAGE_EXIT OK")
        self.info["probes"] = logs.count("WATCH_OK")
        self.info["marker_lock_free"] = not any(
            custody.held(self.root / name)
            for name in ("worker.lock", "supervisor.lock", custody.FAMILY)
        )
        assert self.info["marker_lock_free"]
        assert self.password not in logs and self.password not in json.dumps(self.info)
        assert (self.root / "disabled").exists() and not self.got("external")
        after = continuity(self.root)
        self.info.update(
            full_fk_bound_kill=True,
            all_nine_equal=after == self.before,
            marker_equal=after["marker"] == self.before["marker"],
            config_equal=self.config == self.hashes(),
        )
        assert after == self.before and self.info["config_equal"]

    def evaluate(self):
        k, i = self.kind, self.info
        if (
            k in STOPS
            or self.direct
            or k
            in (
                "sup_kill",
                "quarantine",
                "budget",
                "keylock",
                "noip",
                "orphan",
                "orphan_transport",
                "orphan_native",
                "double_loss",
            )
        ):
            if k not in ("sup_kill", "cancel_ACCEPTING"):
                assert i["listeners"] == 0 and not self.got("engine"), self.label
            if k != "sup_kill":
                assert i["probes"] == 0 and not i["restarts"] or k == "budget"
        if k in STOPS:
            assert bool(i["stop"]) == (k == "cli_pre")
        elif self.direct and k != "before_term":
            assert i["stop"] == 0
        elif k not in LOST | DENIED | DIRECT:
            assert i["stop"] == 0 and i["full"] >= 1
        if k == "tls":
            assert i["rebind"] == 1 and i["workers"] == 1 and i["listeners"] == 2
        else:
            assert i["rebind"] == 0
        if (
            k
            in (
                "freeze",
                "freeze_skip",
                "full_timeout",
                "noprog",
                "worker_freeze",
                "abrupt",
                "before_usr",
                "oldpid",
                "oldnonce",
                "bound",
                "cycle_stall",
                "register",
                "fake_engine",
                "bad_auth",
                "stale_wire",
                "repeat_wire",
                "bad_wire",
                "flood",
                "writerlock",
            )
            or k in PAIR
            or self.label == "hold61"
        ):
            assert i["workers"] == 2 and i["restarts"] == 1, (self.label, i["workers"])
        if k in (
            "pure",
            "pragma",
            "paced",
            "recover",
            "ip_after",
            "ip_churn",
            "noprobes",
            "engine",
            "parity",
            "ip_entry",
        ) or (k == "hold" and self.delay < 60):
            assert (
                i["workers"] == i["listeners"] == 1
                and not i["restarts"]
                and not i["forced"]
            )
        if (
            k in ("pragma", "loop", "noprobes", "recover", "paced", "hold", "engine")
            and 0 < self.delay < 61
        ):
            assert i["start_s"] >= self.delay - 0.2, self.label
        if k == "loop":
            assert i["workers"] == i["full"] == 5 and not i["restarts"]
            assert sum(r["event"] == "sql_begin" for r in i["trace"]) == 5
        if k == "missing_bind_ip":
            assert self.got("bind_ip_lost") and i["start_rc"] == 1
            assert i["workers"] == i["full"] == 1 and not i["restarts"]
            assert not i["listeners"] and not self.got("engine")
            assert custody.read(self.root / custody.STATE)["phase"] == "IP_UNAVAILABLE"
            assert not custody.read(self.root / custody.BUDGET)["marks"]
        if k == "return_bind_ip":
            assert self.got("bind_ip_lost") and self.got("bind_ip_return")
            assert i["workers"] == i["listeners"] == i["full"] == 1
        if k == "thread_failure":
            assert self.got("failed_listener") and i["workers"] == i["full"] == 2
            assert i["listeners"] == i["probes"] == i["restarts"] == 1
        if k == "before_bound":
            assert (
                i["workers"] == i["full"] == i["listeners"] == 1
                and i["start_s"] >= self.delay
            )
        if k == "auth_start":
            assert self.got("held_auth") and self.got("released_auth")
            assert i["start_s"] >= min(self.delay, readiness.AUTH_LIMIT)
            assert i["workers"] == (2 if self.delay > readiness.AUTH_LIMIT else 1)
            assert i["probes"] == 1 and not i["forced"]
        if k == "late_cycle":
            assert self.got("late_cycle_scheduled") and self.got("late_cycle_cancelled")
        if k in ("no_first_cycle", "late_cycle"):
            assert i["start_s"] >= health.STALL and i["workers"] == 2
            assert i["probes"] == i["restarts"] == 1 and not i["forced"]
        if k == "quarantine":
            assert (self.root / storage.BLOCK).exists()
        if k in LOST:
            assert i["workers"] == 1 and self.info["stop"] != 0
        if k in ("before_term", "cli_pre", "worker_freeze", "noprog", "worker"):
            assert i["forced"] == 1

    def execute(self):
        try:
            self.attempt()
        finally:
            self.finish()
        self.evaluate()
        self.info["verified"] = True


def run(label, ws, observer=None):
    assert __debug__ and sys.flags.isolated and sys.flags.no_site
    os.umask(0o077)
    result = {}
    with tempfile.TemporaryDirectory(prefix="s3-") as tmp:
        with patch.dict(os.environ, HOME=tmp):
            trial = Trial(Path(tmp), label, ws)
            try:
                trial.execute()
            finally:
                result.update(trial.info)
                if observer:
                    observer(result)
    return result
