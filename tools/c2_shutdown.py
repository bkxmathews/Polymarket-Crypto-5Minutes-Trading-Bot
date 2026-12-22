"""Run real service entrypoints only in newly provisioned loopback profiles."""

import argparse
from pathlib import Path
import sys
import json

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.test_shutdown import run_case

if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "cases",
        nargs="+",
        choices="long kill stop dns pause disconnect wsfreeze slow overrun cli_wait freeze drain writer backup checking".split(),
    )
    for case in parser.parse_args().cases:
        print(
            json.dumps(run_case(case, 336 if case == "long" else 0, large=True)),
            flush=True,
        )
