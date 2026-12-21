#!/bin/sh
set -eu
python3 -I -S -c 'import sys,sqlite3,ssl; assert sys.version_info >= (3,10); print(sys.version, sqlite3.sqlite_version)'
