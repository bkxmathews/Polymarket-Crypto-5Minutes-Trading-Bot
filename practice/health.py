"""Local health protocol. No browser password, control capability or public bind."""

import hmac
import http.client
import json
import os
import secrets
import socket
import ssl
import stat
import threading
import time
from .readiness import ENGINE_STALL, now as elapsed
from collections import deque
from datetime import datetime, timezone

CHECK = 5
TIMEOUT = 2
STALL = ENGINE_STALL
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


def _private_file(path, flags):
    # The profile lives in Termux private storage. Reject links and special files.
    fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("Arquivo de diagnóstico inseguro")
        if stat.S_IMODE(info.st_mode) != 0o600:
            os.chmod(path, 0o600)
            if stat.S_IMODE(os.fstat(fd).st_mode) != 0o600:
                raise PermissionError("Permissão privada indisponível")
        return os.fdopen(fd, "rb" if flags == os.O_RDONLY else "wb")
    except BaseException:
        os.close(fd)
        raise


def _read_key(path):
    with _private_file(path, os.O_RDONLY) as src:
        value = src.read(33)
    if len(value) != 32:
        raise ValueError("Chave de diagnóstico inválida")
    return value


def key(root):
    """All probe readers and writers serialize on one permanent lock inode."""
    import fcntl

    path = root / "health.key"
    tmp = root / ".health.key.tmp"
    with _private_file(root / "health.key.lock", os.O_WRONLY | os.O_CREAT) as guard:
        deadline = time.monotonic() + 5
        while True:
            try:
                fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("Chave de diagnóstico ocupada")
                time.sleep(0.025)

        # Only this lock holder may own the staging file. A killed writer
        # cannot have handed an unpublished key to a caller.
        tmp.unlink(missing_ok=True)
        try:
            return _read_key(path)
        except FileNotFoundError:
            pass

        try:
            with _private_file(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL) as out:
                out.write(secrets.token_bytes(32))
                out.flush()
                os.fsync(out.fileno())
            # Preserve even a key imported during staging. Invalid keys fail closed.
            try:
                return _read_key(path)
            except FileNotFoundError:
                os.replace(tmp, path)
            directory = os.open(root, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
            return _read_key(path)
        finally:
            tmp.unlink(missing_ok=True)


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
        socket.socket.shutdown(sock, socket.SHUT_RDWR)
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

    def check(self, timeout=TIMEOUT, *, diagnostic=False):
        started = time.monotonic()
        nonce = signed(self.secret)
        path = "/health/ingestion" if diagnostic else "/health"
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
                expired = threading.Event()

                def expire():
                    # shutdown(2) can surface as SSLEOFError, not TimeoutError.
                    # Only attribute it to our clock if this probe fired.
                    expired.set()
                    disconnect(tls)

                timer = threading.Timer(remaining, expire)
                timer.daemon = True
                timer.start()
                try:
                    tls.do_handshake()
                    tls.sendall(
                        (
                            f"GET {path} HTTP/1.0\r\nHost: {self.address}:{self.port}\r\n"
                            f"X-Practice-Probe: {nonce}\r\n\r\n"
                        ).encode()
                    )
                    with http.client.HTTPResponse(tls) as r:
                        r.begin()
                        if r.status != 200:
                            raise ConnectionError(r.status, "probe")
                        result = json.loads(r.read(65536 if diagnostic else 16384))
                    if result["nonce"] != nonce.split(".")[1]:
                        raise ValueError("Resposta inválida")
                    result["ms"] = round(1000 * (time.monotonic() - started))
                    if expired.is_set() or time.monotonic() - started >= timeout:
                        raise TimeoutError()
                    return result
                except ssl.SSLCertVerificationError:
                    raise
                except (OSError, http.client.HTTPException, ValueError) as exc:
                    if expired.is_set():
                        raise TimeoutError() from exc
                    raise
                finally:
                    timer.cancel()
                    timer.join()


class Pulse:
    """Monotonic progress of independent work, not a synthetic timer."""

    def __init__(self):
        self.lock = threading.Lock()
        self.cycles = 0
        self.completed_at = 0
        self.mode = "STARTING"
        self.beats = {"engine": (time.monotonic(), "STARTING")}

    def beat(self, name, state):
        with self.lock:
            self.beats[name] = (time.monotonic(), state)

    def cycle(self, mode):
        with self.lock:
            self.cycles += 1
            self.completed_at = elapsed()
            self.mode = mode
            self.beats["engine"] = (time.monotonic(), "COMPLETED")

    def completed(self):
        with self.lock:
            return self.cycles, self.completed_at

    def snapshot(self):
        with self.lock:
            now = time.monotonic()
            rows = {
                k: dict(age=round(max(0, now - t), 2), state=v)
                for k, (t, v) in self.beats.items()
            }
            return dict(
                pid=os.getpid(),
                mode=self.mode,
                cycle_mode=self.mode,
                cycles=self.cycles,
                completed_us=int(self.completed_at * 1e6),
                beats=rows,
            )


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
    """Legacy diagnostic model. Service authority is supervision.Monitor, never this counter."""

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
