"""Local provisioning and durable, revocable browser sessions."""

import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import sqlite3
import ssl
import subprocess
import tempfile
import time
from contextlib import closing, contextmanager
from http.cookies import SimpleCookie
from pathlib import Path
from .market import require

LAN = tuple(
    ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)
TTL = 7 * 86400
COOKIE = "__Host-practice"
ROUNDS = 600000


def private(ip):
    address = ipaddress.IPv4Address(ip)
    return any(address in net for net in LAN)


def host(ip):
    require(ip == "127.0.0.1" or private(ip), "Escolha um IPv4 privado da rede local")
    return ip


def digest(password, salt):
    return hashlib.pbkdf2_hmac(
        "sha256", password.encode(), bytes.fromhex(salt), ROUNDS
    ).hex()


def provision(root, password, address="127.0.0.1"):
    """One-use issuer. Retain only the public CA and the server's own key."""
    host(address)
    require(
        14 <= len(password) <= 128 and not password.isspace(), "Use 14 a 128 caracteres"
    )
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(root, 0o700)
    salt = secrets.token_hex(16)
    folder = _issue(root, address)
    _activate(
        root,
        folder,
        dict(
            address=address,
            profile=folder.name,
            salt=salt,
            verifier=digest(password, salt),
        ),
    )
    return folder / "practice-ca.crt"


def _activate(root, folder, config):
    # Only switch the active profile after certificate, key and chain validation.
    path = folder / "access.tmp"
    path.write_text(json.dumps(config))
    path.replace(root / "access.json")


def _issue(root, address):
    profile = secrets.token_hex(12)
    folder = root / profile
    folder.mkdir(mode=0o700)

    def openssl(*args):
        subprocess.run(
            ["openssl", *args],
            cwd=folder,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )

    with tempfile.TemporaryDirectory(dir=folder) as temp:
        issuer = os.path.join(temp, "issuer.key")
        # Never rely on distro-specific req extensions or implicit SKI/AKI.
        req = Path(temp) / "req.cnf"
        req.write_text("[req]\ndistinguished_name=dn\n[dn]\n")
        openssl(
            "req",
            "-new",
            "-x509",
            "-newkey",
            "ec",
            "-pkeyopt",
            "ec_paramgen_curve:prime256v1",
            "-noenc",
            "-config",
            str(req),
            "-days",
            "370",
            "-keyout",
            issuer,
            "-out",
            "practice-ca.crt",
            "-subj",
            "/CN=Practice " + profile,
            "-addext",
            "basicConstraints=critical,CA:TRUE,pathlen:0",
            "-addext",
            "keyUsage=critical,keyCertSign,cRLSign",
            "-addext",
            "subjectKeyIdentifier=hash",
            "-addext",
            "authorityKeyIdentifier=keyid:always",
        )
        csr = os.path.join(temp, "req")
        openssl(
            "req",
            "-new",
            "-newkey",
            "ec",
            "-pkeyopt",
            "ec_paramgen_curve:prime256v1",
            "-noenc",
            "-config",
            str(req),
            "-keyout",
            "server.key",
            "-subj",
            "/CN=" + address,
            "-out",
            csr,
        )
        ext = os.path.join(temp, "ext")
        with open(ext, "w") as f:
            f.write(
                "subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid:always\n"
                "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth\nsubjectAltName=IP:"
                + address
                + "\n"
            )
        openssl(
            "x509",
            "-req",
            "-in",
            csr,
            "-CA",
            "practice-ca.crt",
            "-CAkey",
            issuer,
            "-set_serial",
            "0x" + secrets.token_hex(16),
            "-days",
            "365",
            "-extfile",
            ext,
            "-out",
            "server.crt",
        )
        openssl(
            "verify",
            "-x509_strict",
            "-purpose",
            "sslserver",
            "-CAfile",
            "practice-ca.crt",
            "-verify_ip",
            address,
            "server.crt",
        )
    _strict_server(folder, address)
    return folder


def _strict_server(folder, address):
    """Exercise the runtime TLS stack without opening a port or trusting system CAs."""
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.minimum_version = ssl.TLSVersion.TLSv1_2
    server.load_cert_chain(folder / "server.crt", folder / "server.key")
    client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    client.verify_flags |= ssl.VERIFY_X509_STRICT
    client.load_verify_locations(cafile=str(folder / "practice-ca.crt"))
    incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
    peer_in, peer_out = ssl.MemoryBIO(), ssl.MemoryBIO()
    left = client.wrap_bio(incoming, outgoing, server_hostname=address)
    right = server.wrap_bio(peer_in, peer_out, server_side=True)
    for _ in range(12):
        complete = True
        for endpoint, sender, receiver in (
            (left, outgoing, peer_in),
            (right, peer_out, incoming),
        ):
            try:
                endpoint.do_handshake()
            except ssl.SSLWantReadError:
                complete = False
            if sender.pending:
                receiver.write(sender.read())
        if complete:
            return server
    raise ssl.SSLError("Handshake local incompleto")


def _profile(root):
    path = root / "access.json"
    require(path.is_file(), "Configure primeiro com bash server.sh setup")
    config = json.loads(path.read_text())
    host(config["address"])
    return config, root / config.get("tls_profile", config["profile"])


def repair_tls(root):
    """Caller must hold both service locks. Keep auth storage and the old CA intact."""
    config, folder = _profile(root)
    address = config["address"]
    try:
        _strict_server(folder, address)
    except (ssl.SSLError, FileNotFoundError):
        replacement = _issue(root, address)
        _activate(root, replacement, dict(config, tls_profile=replacement.name))
        return replacement / "practice-ca.crt"
    return None


class Access:
    def __init__(self, root):
        self.config, folder = _profile(root)
        self.address = self.config["address"]
        self.ca = folder / "practice-ca.crt"
        try:
            self.tls = _strict_server(folder, self.address)
        except (ssl.SSLError, FileNotFoundError) as exc:
            raise ValueError(
                f"TLS inválido ({exc}). Confira o relógio e execute bash server.sh repair-tls com o serviço parado."
            ) from exc
        folder = root / self.config["profile"]
        self.path = folder / "access.sqlite"
        with self.tx() as db:
            db.execute(
                "create table if not exists sessions(hash text primary key,tag text,created real,expires real)"
            )
            db.execute("create table if not exists attempts(ip text,at real)")

    @contextmanager
    def tx(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            yield db

    def available(self):
        """Probe the login write path without recording an attempt or credentials."""
        for field, size in (("salt", 32), ("verifier", 64)):
            value = self.config.get(field)
            if (
                type(value) is not str
                or len(value) != size
                or not all(c in "0123456789abcdef" for c in value)
            ):
                return False
        try:
            uri = self.path.resolve().as_uri() + "?mode=rw"
            with closing(sqlite3.connect(uri, uri=True, timeout=0.05)) as db:
                db.execute("begin immediate")
                # Exercise the actual INSERT permissions, column layout and
                # write lock without inserting even a provisional row.
                db.execute(
                    "insert into sessions select hash,tag,created,expires from sessions where 0"
                )
                db.execute("insert into attempts select ip,at from attempts where 0")
                db.rollback()
            return True
        except (OSError, sqlite3.Error):
            return False

    def login(self, ip, password):
        require(isinstance(password, str) and len(password) <= 128, "Entrada inválida")
        with self.tx() as db:
            # Serialize attempts across request threads, including successful logins.
            db.execute("begin immediate")
            now = time.time()
            db.execute("delete from attempts where at<=?", (now - 900,))
            count, own = db.execute(
                "select count(*),coalesce(sum(ip=?),0) from attempts", (ip,)
            ).fetchone()
            if count >= 20 or own >= 5:
                return 429, None
            if not hmac.compare_digest(
                digest(password, self.config["salt"]), self.config["verifier"]
            ):
                db.execute("insert into attempts values(?,?)", (ip, now))
                return 401, None
            db.execute("delete from attempts where ip=?", (ip,))
            db.execute("delete from sessions where expires<=?", (now,))
            token = secrets.token_urlsafe(32)
            db.execute(
                "insert into sessions values(?,?,?,?)",
                (token_hash(token), secrets.token_hex(6), now, now + TTL),
            )
            return 200, token

    def session(self, raw):
        jar = SimpleCookie()
        jar.load(raw)
        if COOKIE not in jar:
            return None
        token = jar[COOKIE].value
        key = token_hash(token)
        now = time.time()
        with self.tx() as db:
            row = db.execute(
                "select tag from sessions where hash=? and created<=? and expires>?",
                (key, now, now),
            ).fetchone()
        if row:
            return key, row[0], hashlib.sha256(("csrf/" + token).encode()).hexdigest()

    def revoke(self, key):
        with self.tx() as db:
            db.execute("delete from sessions where hash=?", (key,))


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()
