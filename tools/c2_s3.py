"""Offline S3 release gate. Redirect JSONL to a private file. See C2_S3_TERMUX.md."""

import os
from pathlib import Path
import signal
import sys
import json

if not (
    __debug__ and sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode
):
    raise SystemExit("python -I -S -B tools/c2_s3.py smoke|audit|extra|casos")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests import startup_lab as lab


def main(args):
    if not args:
        raise SystemExit("smoke | audit | extra | pair | nomes de casos")
    groups = dict(
        audit=list(lab.AUDIT),
        extra=list(lab.EXTRA),
        portable=[k for k, v in lab.AUDIT.items() if v[0] not in lab.PAIR],
        pair=["pair_aux", "pair_worker"],
        smoke=[
            "base0",
            "cli6",
            "activation_term",
            "cancel_ENGINE_ARMED",
            "register",
            "bad_wire",
            "pragma0",
        ],
    )
    labels = [name for a in args for name in groups.get(a, [a])]
    if len(labels) != len(set(labels)) or not set(labels) <= lab.CASES.keys():
        raise SystemExit("Caso inválido ou repetido")
    linux = (
        sys.platform == "linux"
        and not hasattr(sys, "getandroidapilevel")
        and "ANDROID_ROOT" not in os.environ
    )
    if any(lab.CASES[n][0] in lab.PAIR for n in labels) and not (
        linux and hasattr(os, "pidfd_open") and hasattr(signal, "pidfd_send_signal")
    ):
        raise SystemExit("Par pidfd exclusivamente Linux. Use portable e extra.")
    if linux:
        import ctypes

        assert ctypes.CDLL(None).prctl(36, 1, 0, 0, 0) == 0
    ws = Path.home() / ".poly-practice/stream/websockets"
    for label in labels:
        print("START", label, file=sys.stderr, flush=True)

        def record(result):
            print(
                json.dumps(
                    dict(result, observer_subreaper=linux), separators=(",", ":")
                ),
                flush=True,
            )

        result = lab.run(label, ws, record)
        print("OK", label, result["elapsed"], "s", file=sys.stderr, flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
