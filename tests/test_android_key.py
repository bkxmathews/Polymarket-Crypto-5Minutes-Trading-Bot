"""Termux key publication under contention and abrupt process death."""

from concurrent.futures import ThreadPoolExecutor
import hmac
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from practice import health

CHILD = """
import os,sys,hmac,time
from pathlib import Path
if hasattr(os,'link'):
    del os.link
sys.path.append(sys.argv[1])
from practice import health
root=Path(sys.argv[2])
phase=sys.argv[3]
replace=os.replace
def publish(src,dst):
    if phase=='before':
        os._exit(71)
    replace(src,dst)
    if phase=='after':
        os._exit(72)
os.replace=publish
if phase=='race':
    (root / ('ready-'+str(os.getpid()))).touch()
    end=time.monotonic()+15
    while not (root/'go').exists():
        if time.monotonic()>end:
            raise TimeoutError
        time.sleep(.01)
assert not hasattr(os,'link')
print(hmac.digest(health.key(root), b'test', 'sha256').hex())
"""


class AndroidKey(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.path = self.root / "health.key"
        self.tmp = self.root / ".health.key.tmp"

    def child(self, phase):
        return subprocess.run(
            [
                sys.executable,
                "-I",
                "-S",
                "-c",
                CHILD,
                str(Path(__file__).resolve().parents[1]),
                str(self.root),
                phase,
            ],
            capture_output=True,
            timeout=25,
            text=True,
        )

    def test_simultaneous_first_publish(self):
        import time

        with ThreadPoolExecutor(max_workers=6) as pool:
            jobs = [pool.submit(self.child, "race") for _ in range(6)]
            end = time.monotonic() + 12
            while len(list(self.root.glob("ready-*"))) < 6 and time.monotonic() < end:
                time.sleep(0.02)
            ready = len(list(self.root.glob("ready-*")))
            (self.root / "go").touch()
            self.assertEqual(ready, 6)
            results = [j.result() for j in jobs]
            for r in results:
                self.assertEqual(r.returncode, 0, r.stderr)
            tag = hmac.digest(health.key(self.root), b"test", "sha256").hex()
            self.assertTrue(
                all(hmac.compare_digest(r.stdout.strip(), tag) for r in results)
            )
            self.assertTrue(
                all(
                    pool.map(
                        lambda _: health.key(self.root) == self.path.read_bytes(),
                        range(30),
                    )
                )
            )
        self.assertFalse(self.tmp.exists())
        for name in ("health.key", "health.key.lock"):
            self.assertEqual((self.root / name).stat().st_mode & 0o777, 0o600)

    def test_crash_before_replace(self):
        self.assertEqual(self.child("before").returncode, 71)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.tmp.stat().st_size, 32)
        self.tmp.write_bytes(b"partial")
        self.assertEqual(len(health.key(self.root)), 32)
        self.assertFalse(self.tmp.exists())

    def test_crash_after_replace(self):
        self.assertEqual(self.child("after").returncode, 72)
        existing = self.path.read_bytes()
        self.assertEqual(len(existing), 32)
        with patch("practice.health.secrets.token_bytes", side_effect=AssertionError):
            self.assertTrue(hmac.compare_digest(existing, health.key(self.root)))

    def test_existing_key_and_mode(self):
        self.path.write_bytes(os.urandom(32))
        self.path.chmod(0o644)
        previous = self.path.read_bytes()
        inode = self.path.stat().st_ino
        self.tmp.write_bytes(os.urandom(32))
        with patch("practice.health.os.replace", side_effect=AssertionError):
            self.assertTrue(hmac.compare_digest(health.key(self.root), previous))
        self.assertEqual(self.path.stat().st_ino, inode)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertFalse(self.tmp.exists())

    def test_invalid_key_fails_closed(self):
        for size in (0, 31, 33):
            original = os.urandom(size)
            self.path.write_bytes(original)
            with self.assertRaises(ValueError):
                health.key(self.root)
            self.assertTrue(self.path.read_bytes() == original)

    @unittest.skipUnless(
        hasattr(os, "symlink"), "symlink indisponível para montar o teste"
    )
    def test_reject_symlink(self):
        other = self.root / "other"
        other.write_bytes(os.urandom(32))
        self.path.symlink_to(other)
        with self.assertRaises(OSError):
            health.key(self.root)
        self.assertTrue(self.path.is_symlink())

    def test_no_publish_after_fsync_failure(self):
        with patch("practice.health.os.fsync", side_effect=OSError):
            with self.assertRaises(OSError):
                health.key(self.root)
        self.assertFalse(self.path.exists())
        self.assertFalse(self.tmp.exists())
        self.assertEqual(len(health.key(self.root)), 32)
