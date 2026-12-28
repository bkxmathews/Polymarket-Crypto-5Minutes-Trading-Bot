"""Bounded JSON IPC. Only the calling feed thread owns the parent socket."""

import json
import math
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import threading
import time
from collections import Counter, deque
from contextlib import contextmanager

from . import lifecycle

ENV = (
    "PATH",
    "PREFIX",
    "TMPDIR",
    "LANG",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "LD_LIBRARY_PATH",
    "ANDROID_ROOT",
    "ANDROID_DATA",
)


class TransportError(ConnectionError):
    pass


class Channel:
    def __init__(self, owner, url, opts):
        self.owner = owner
        self.origin = url
        self.generation = secrets.token_hex(16)
        self.seq = self.out = 0
        self.buffer = bytearray()
        self.last = time.monotonic()
        self.limit = opts["max_size"]
        self.cancel = threading.Event()
        self.sock, other = socket.socketpair()
        with other:
            cfg = dict(
                packages=str(owner.packages),
                url=url,
                generation=self.generation,
                origin=url,
                options=opts,
                parent=os.getpid(),
                ca=None,
            )
            if owner.loopback:
                port, ca = owner.loopback
                cfg.update(
                    url=f"wss://127.0.0.1:{port}/"
                    + ("market" if url.endswith("/market") else "spot"),
                    ca=str(ca),
                )
            try:
                self.process = subprocess.Popen(
                    [
                        sys.executable,
                        "-I",
                        "-S",
                        "-B",
                        str(Path(__file__).with_name("ws_child.py")),
                        json.dumps(cfg),
                    ],
                    stdin=other,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    close_fds=True,
                    pass_fds=lifecycle.inherited(),
                    env={k: os.environ[k] for k in ENV if k in os.environ},
                )
                lifecycle.note("SPAWN", kind="transport", child=self.process.pid)
            except BaseException:
                self.sock.close()
                if hasattr(self, "process"):
                    self.process.kill()
                    self.process.wait(timeout=1)
                raise

    def read(self, until, opening=False):
        while b"\n" not in self.buffer:
            if self.cancel.is_set():
                raise TransportError("cancel")
            now = time.monotonic()
            if not opening and now - self.last > 4:
                raise TransportError("heartbeat")
            if now >= until:
                raise TimeoutError()
            self.sock.settimeout(min(0.25, until - now))
            try:
                chunk = self.sock.recv(65536)
            except TimeoutError:
                continue
            if not chunk:
                raise TransportError("closed")
            self.buffer.extend(chunk)
            if len(self.buffer) > 6 * self.limit + 67000:
                raise TransportError("oversize")
        line, _, self.buffer = self.buffer.partition(b"\n")
        return self.validate(json.loads(line))

    def validate(self, frame):
        gen, source, n, wall, mono, kind, value = frame
        now = time.monotonic()
        if (
            self.cancel.is_set()
            or (gen, source) != (self.generation, self.origin)
            or type(n) is not int
            or n != self.seq + 1
            or not isinstance(value, str)
            or not all(type(x) is float and math.isfinite(x) for x in [wall, mono])
            or not 0 <= now - mono <= 2
            or abs(time.time() - wall - (now - mono)) > 1
            or mono < self.last
            or kind not in ("data", "error", "ready", "beat")
        ):
            raise TransportError("invalid_or_stale")
        self.seq = n
        self.last = mono
        self.received = (wall, mono)
        if kind == "error":
            raise TransportError(
                value if value.isidentifier() and len(value) < 64 else "child"
            )
        if kind == "data":
            if len(value.encode()) > self.limit:
                raise TransportError("oversize")
            with self.owner.lock:
                self.owner.latencies.append(1000 * (now - mono))
                self.owner.stats["received"] += 1
        return kind, value

    def recv(self, timeout):
        until = time.monotonic() + timeout
        while True:
            kind, v = self.read(until)
            if kind == "data":
                return v
            if kind != "beat":
                raise TransportError("unexpected")

    def send(self, value):
        self.out += 1
        data = json.dumps([self.generation, self.out, value]).encode() + b"\n"
        if len(data) > 16384 or self.cancel.is_set():
            raise TransportError("command")
        self.sock.settimeout(1)
        self.sock.sendall(data)

    def close(self):
        self.sock.close()
        for action in (None, self.process.terminate, self.process.kill):
            if action:
                action()
            try:
                self.process.wait(timeout=1.5 if not action else 0.5)
                lifecycle.note(
                    "REAP",
                    kind="transport",
                    child=self.process.pid,
                    rc=self.process.returncode,
                )
                return
            except subprocess.TimeoutExpired:
                continue
        raise TransportError("unreaped")


class Broker:
    def __init__(self, packages, *, loopback=None):
        self.packages = packages
        self.loopback = loopback
        self.lock = threading.Lock()
        self.sessions = {}
        self.closed = False
        self.stats = Counter()
        self.latencies = deque(maxlen=2048)

    @contextmanager
    def __call__(self, url, **opts):
        with self.lock:

            def routes(endpoint):
                return (
                    set(endpoint.split("streams=")[-1].split("/"))
                    if "streams=" in endpoint
                    else {endpoint}
                )

            if (
                self.closed
                or len(self.sessions) >= 3
                or any(routes(url) & routes(x) for x in self.sessions)
            ):
                raise TransportError("busy")
            ch = Channel(self, url, opts)
            try:
                self.sessions[url] = ch
                self.stats["spawned"] += 1
            except BaseException:
                ch.close()
                raise
        try:
            if ch.read(time.monotonic() + opts["open_timeout"] + 3, True)[0] != "ready":
                raise TransportError("handshake")
            yield ch
        except Exception as exc:
            with self.lock:
                self.stats["aborted"] += 1
                if isinstance(exc, TransportError):
                    self.stats[str(exc)] += 1
            raise
        finally:
            ch.close()
            with self.lock:
                self.stats["reaped"] += 1
                del self.sessions[url]

    def status(self):
        from .feeds import percentiles

        with self.lock:
            return dict(
                counts=dict(self.stats),
                ipc_ms=percentiles(self.latencies),
                children=[
                    dict(
                        pid=c.process.pid,
                        generation=c.generation,
                        seq=c.seq,
                        age=round(time.monotonic() - c.last, 3),
                    )
                    for c in self.sessions.values()
                ],
            )

    def stop(self):
        with self.lock:
            self.closed = True
            for c in self.sessions.values():
                c.cancel.set()
        until = time.monotonic() + 3
        while self.status()["children"]:
            if time.monotonic() > until:
                raise TimeoutError("Transporte ainda ativo")
            time.sleep(0.02)
