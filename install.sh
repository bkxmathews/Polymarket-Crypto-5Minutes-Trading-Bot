#!/bin/sh
set -eu
python3 -I -S -c 'import sys,sqlite3,ssl; assert sys.version_info >= (3,10); print(sys.version, sqlite3.sqlite_version, ssl.OPENSSL_VERSION)'
command -v openssl >/dev/null || { echo 'Instale openssl-tool no Termux'; exit 1; }
openssl version
python3 -I -S -c 'import fcntl,hashlib; assert callable(hashlib.pbkdf2_hmac)'
