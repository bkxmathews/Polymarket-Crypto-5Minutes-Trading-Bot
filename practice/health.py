"""Local health protocol. No browser password, control capability or public bind."""

import hmac
import http.client
import json
import os
import secrets
import socket
import ssl
import threading
import time
from collections import deque
from datetime import datetime, timezone

CHECK = 5
TIMEOUT = 2
STALL = 90
GRACE = 25
FAILURES = 3


def log(root, kind, detail=""):
    line = f"{datetime.now(timezone.utc).isoformat()} {kind} {detail}\n"
    with (root / "service.log").open("a") as out:
        out.write(line)


def error(exc):
    return (
        type(exc).__name__
        + ":"
        + str(getattr(exc, "verify_code", None) or getattr(exc, "errno", None) or "-")
    )


def local_ip(address):
    # Android permits a local bind even when interface enumeration is forbidden.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((address, 0))
        except OSError as exc:
            import errno

            if exc.errno in (errno.EADDRNOTAVAIL, errno.ENETDOWN, errno.ENETUNREACH):
                return False
            raise
    return True


def key(root):
    # Independent random key with no authority over user sessions or commands.
    path = root / "health.key"
    if not path.exists():
        tmp = root / ("health-" + secrets.token_hex(8))
        with os.fdopen(
            os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb"
        ) as out:
            out.write(secrets.token_bytes(32))
        try:
            os.link(tmp, path)  # publish once even if status races first startup
        except FileExistsError:
            pass
        finally:
            tmp.unlink()
    value = path.read_bytes()
    if len(value) != 32:
        raise ValueError("Chave de diagnóstico inválida")
    return value


def signed(secret):
    challenge = f"{int(time.time())}.{secrets.token_hex(16)}"
    return challenge + "." + hmac.digest(secret, challenge.encode(), "sha256").hex()


def authorized(secret, header):
    try:
        stamp, nonce, mac = header.split(".")
        return (
            len(nonce) == 32
            and abs(time.time() - int(stamp)) <= 15
            and hmac.compare_digest(
                mac, hmac.digest(secret, (stamp + "." + nonce).encode(), "sha256").hex()
            )
        )
    except (TypeError, ValueError, AttributeError):
        return False


def disconnect(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


class Probe:
    def __init__(self, root, access, port):
        self.address = access.address
        self.port = port
        self.secret = key(root)
        self.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self.ctx.verify_flags |= ssl.VERIFY_X509_STRICT
        self.ctx.load_verify_locations(cafile=str(access.ca))

    def check(self, timeout=TIMEOUT):
        started = time.monotonic()
        nonce = signed(self.secret)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as raw:
            raw.settimeout(timeout)
            raw.connect((self.address, self.port))
            with self.ctx.wrap_socket(
                raw, server_hostname=self.address, do_handshake_on_connect=False
            ) as tls:
                remaining = timeout - (time.monotonic() - started)
                if remaining <= 0:
                    raise TimeoutError()
                tls.settimeout(remaining)
                timer = threading.Timer(remaining, disconnect, (tls,))
                timer.daemon = True
                timer.start()
                try:
                    tls.do_handshake()
                    tls.sendall(
                        (
                            f"GET /health HTTP/1.0\r\nHost: {self.address}:{self.port}\r\n"
                            f"X-Practice-Probe: {nonce}\r\n\r\n"
                        ).encode()
                    )
                    with http.client.HTTPResponse(tls) as r:
                        r.begin()
                        if r.status != 200:
                            raise ConnectionError(r.status, "probe")
                        result = json.loads(r.read(16384))
                    if result["nonce"] != nonce.split(".")[1]:
                        raise ValueError("Resposta inválida")
                    result["ms"] = round(1000 * (time.monotonic() - started))
                    return result
                finally:
                    timer.cancel()


class Pulse:
    """Monotonic progress of independent work, not a synthetic timer."""

    def __init__(self):
        self.lock = threading.Lock()
        self.mode = "STARTING"
        self.beats = {"engine": (time.monotonic(), "STARTING")}

    def beat(self, name, state):
        with self.lock:
            self.beats[name] = (time.monotonic(), state)

    def cycle(self, mode):
        with self.lock:
            self.mode = mode
            self.beats["engine"] = (time.monotonic(), "COMPLETED")

    def snapshot(self):
        with self.lock:
            now = time.monotonic()
            rows = {
                k: dict(age=round(max(0, now - t), 2), state=v)
                for k, (t, v) in self.beats.items()
            }
            return dict(pid=os.getpid(), mode=self.mode, beats=rows)


class Window:
    def __init__(self, limit, span):
        self.limit = limit
        self.span = span
        self.actions = deque()

    def take(self, now):
        while self.actions and now - self.actions[0] >= self.span:
            self.actions.popleft()
        if len(self.actions) >= self.limit:
            return False
        self.actions.append(now)
        return True


class Watch:
    """Independent consecutive-failure counters. Suspend gaps are not failures."""

    def __init__(self):
        self.last = None
        self.failures = 0
        self.stalled = 0
        self.offline = False
        self.grace = 0

    def evaluate(self, now, available, report):
        resumed = self.last is not None and (
            now - self.last > CHECK * 3 or now < self.last
        )
        self.last = now
        if resumed or not available or self.offline:
            self.failures = self.stalled = 0
            self.offline = not available
            self.grace = now + GRACE
            return "OFFLINE" if not available else "RESUME"
        if report is None:
            self.stalled = 0
            self.failures += 1
            if self.failures >= FAILURES * 2:
                return "RESTART"
            if self.failures == FAILURES:
                return "REBIND"
            return "FAILED"
        self.failures = 0
        if report["beats"]["engine"]["age"] > STALL and now >= self.grace:
            self.stalled += 1
            return "RESTART" if self.stalled >= FAILURES else "STALLED"
        self.stalled = 0
        return "OK"
