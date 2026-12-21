"""Timed records are emitted only when a stage really ran."""

import time
from contextlib import contextmanager


@contextmanager
def stage(data, agent, inputs):
    started = time.perf_counter_ns()
    row = dict(agent=agent, at=time.time(), inputs=inputs)
    data.setdefault("agents", []).append(row)
    try:
        yield row
    except Exception as exc:
        row.update(
            decision="VETO",
            reason=str(exc)[:140] if type(exc) == ValueError else type(exc).__name__,
        )
        raise
    finally:
        row["elapsed_us"] = (time.perf_counter_ns() - started) // 1000
