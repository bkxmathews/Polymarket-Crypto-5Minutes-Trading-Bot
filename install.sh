#!/bin/sh
set -eu
python3 -I -S -c 'import sys,sqlite3,ssl; assert sys.version_info >= (3,10); print(sys.version, sqlite3.sqlite_version, ssl.OPENSSL_VERSION)'
command -v openssl >/dev/null || { echo 'Instale openssl-tool no Termux'; exit 1; }
openssl version
python3 -I -S -c 'import fcntl,hashlib; assert callable(hashlib.pbkdf2_hmac)'
# Exercise the actual native primitives on a disposable private profile.
cd "$(dirname "$0")"
python3 -I -S - <<'PY'
import hmac, signal, socket, ssl, sys, tempfile
from pathlib import Path
sys.path.append(str(Path.cwd()))
from practice import health

for module, names in (
    (signal, ("SIGUSR1", "SIGTERM", "SIGKILL")),
    (socket, ("SO_ACCEPTCONN", "SHUT_RDWR")),
    (ssl, ("VERIFY_X509_STRICT",)),
):
    for name in names:
        if not hasattr(module, name):
            raise SystemExit(f"Recurso necessário ausente: {module.__name__}.{name}")
with tempfile.TemporaryDirectory() as folder:
    root = Path(folder)
    if not hmac.compare_digest(health.key(root), health.key(root)):
        raise SystemExit("Chaves de diagnóstico divergentes")
print("Diagnóstico local OK · trava, publicação atômica e leitura da chave")
PY
