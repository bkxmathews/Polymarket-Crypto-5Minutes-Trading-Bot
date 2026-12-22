"""C2: real TLS, no external network or actual profile."""

import os
import signal
from pathlib import Path
import tempfile
import time
import threading
import sys
import unittest
from practice import access, feeds, risk
from practice.ledger import Ledger
from practice.transport import Broker, Channel, TransportError

try:
    import websockets
except ImportError:
    sys.path.append(str(Path.home() / ".poly-practice/stream"))
    try:
        import websockets
    except ImportError:
        websockets = None


class IPC(unittest.TestCase):
    def test_stale_generation_duplicate_and_sequence(self):
        c = Channel.__new__(Channel)
        c.generation = "new"
        c.origin = "spot"
        c.cancel = threading.Event()
        c.last = c.seq = 0

        def beat(gen="new", source="spot", seq=1, offset=0):
            return c.validate(
                [
                    gen,
                    source,
                    seq,
                    time.time() + offset,
                    time.monotonic() + offset,
                    "beat",
                    "",
                ]
            )

        for bad in [
            ("old",),
            ("new", "market"),
            ("new", "spot", 2),
            ("new", "spot", 1, -5),
            ("new", "spot", 1, 2),
        ]:
            with self.assertRaises(TransportError):
                beat(*bad)
        beat()
        with self.assertRaises(TransportError):
            beat()
        c.cancel.set()
        with self.assertRaises(TransportError):
            beat(seq=2)


@unittest.skipUnless(websockets, "requires optional public stream package")
class LiveIPC(unittest.TestCase):
    def setUp(self):
        from websockets.sync.server import serve

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        ca = access.provision(root, "disposable-password-017")
        self.store = Ledger(root / "practice.sqlite")
        self.end = threading.Event()
        self.flood = threading.Event()

        def handler(ws):
            ws.send("ready")
            self.flood.wait(5)
            try:
                while not self.end.is_set():
                    ws.send("X" * 65000)
            except Exception:
                pass

        peer = serve(
            handler, "127.0.0.1", 0, ssl=access.Access(root).tls, close_timeout=0.3
        )
        thread = threading.Thread(target=peer.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(peer.shutdown)
        self.addCleanup(self.flood.set)
        self.addCleanup(self.end.set)
        self.b = Broker(
            Path(websockets.__file__).resolve().parents[1],
            loopback=(peer.socket.getsockname()[1], ca),
        )
        self.addCleanup(self.b.stop)

    def open(self):
        return self.b(
            feeds.url_for(("btc",), "trade"),
            max_size=65536,
            max_queue=32,
            open_timeout=5,
            close_timeout=0.3,
            ping_interval=15,
            ping_timeout=10,
        )

    def test_kill_under_pressure_and_child_failure(self):
        with self.store.tx(), self.store.gate.lock.open("rb") as marker:
            os.set_inheritable(marker.fileno(), True)
            with self.open() as ws:
                self.assertEqual(ws.recv(2), "ready")
                fd = Path(f"/proc/{ws.process.pid}/fd")
                if (
                    sys.platform.startswith("linux")
                    and "ANDROID_ROOT" not in os.environ
                ):
                    paths = [os.readlink(p) for p in fd.iterdir()]
                    self.assertFalse(
                        any(str(self.store.path.parent) in p for p in paths)
                    )
                with self.assertRaises(TransportError), self.open():
                    pass
                self.flood.set()
                time.sleep(0.25)
                k = risk.command(self.store, "KILL")
                self.assertTrue(k["blocked"] and k["persisted"] and not k["recorded"])
                ws.process.kill()
                self.assertTrue(risk.command(self.store, "KILL")["persisted"])
            with self.open() as second:
                self.assertNotEqual(ws.generation, second.generation)
                self.assertTrue(risk.command(self.store, "KILL")["blocked"])
        restored = Ledger(self.store.path)
        self.assertTrue(restored.gate.inspect()["blocked"])
        self.assertEqual(self.b.stats["reaped"], 2)

    def test_cancel_during_read(self):
        event = threading.Event()
        errors = []

        def run():
            try:
                with self.open() as ws:
                    ws.recv(2)
                    event.set()
                    ws.recv(20)
            except TransportError as exc:
                errors.append(str(exc))

        th = threading.Thread(target=run)
        th.start()
        self.assertTrue(event.wait(5))
        self.b.stop()
        th.join(2)
        self.assertEqual(errors, ["cancel"])
        self.assertEqual(self.b.stats["reaped"], 1)

    @unittest.skipUnless(
        hasattr(os, "kill")
        and hasattr(signal, "SIGSTOP")
        and hasattr(signal, "SIGKILL"),
        "Requires SIGSTOP and SIGKILL",
    )
    def test_unresponsive_transport_reaped(self):
        import signal

        with self.open() as ws:
            self.assertEqual(ws.recv(2), "ready")
            os.kill(ws.process.pid, signal.SIGSTOP)
            try:
                with self.assertRaisesRegex(TransportError, "heartbeat"):
                    ws.recv(8)
            finally:
                self.assertTrue(risk.command(self.store, "KILL")["blocked"])
        self.assertEqual(ws.process.returncode, -signal.SIGKILL)
        self.assertFalse(self.b.status()["children"])
