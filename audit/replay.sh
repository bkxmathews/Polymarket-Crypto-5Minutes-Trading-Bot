#!/usr/bin/env bash
set -eu
A=$(cd "$(dirname "$0")" && pwd)
P="$PWD/venv/bin/python"
test "$(git rev-parse HEAD)" = 71f529d98d1b94f63076b4b61c88a44292ff0c7d
test -x "$P"
d=$(mktemp -d)
git archive HEAD -- . ':(exclude)*.env*' | tar -xC "$d"
cd "$d"
echo "Temporary copy $d"
run_offline() {
 env -i PATH="$PATH" HOME="$d" "$P" "$A/offline.py" "$@"
}
run_offline pytest -q --continue-on-collection-errors || echo "Full pytest exit $?"
run_offline pytest tests/ -q
run_offline core/*/test*.py execution/test_execution.py data_sources/test.py test.py
run_offline probe
