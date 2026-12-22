"""Read-only, bounded service diagnostics. No financial controls."""

import os
import threading
import time
from . import traffic


def resources():
    info = dict(
        pid=os.getpid(),
        cpu_s=time.process_time(),
        threads=threading.active_count(),
        rss_kib=None,
    )
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    info["rss_kib"] = int(line.split()[1])
                if line.startswith("Threads:"):
                    info["native_threads"] = int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return info


def compact(hub):
    data = hub.report()
    return dict(
        resources=resources(),
        http=traffic.report(),
        sync=data["sync"],
        stream=dict(
            channel=data["channel"],
            split=data["split"],
            ws=data["websocket"],
            profile_error=data["profile_error"],
        ),
        queue_peak=data["queue_peak"],
        errors=data["errors"],
        market_ws=data["market_ws"],
        transport=data.get("transport"),
        assets={
            a: dict(
                quality=v["quality"],
                state=v["state"],
                usable=v["usable"],
                bars=len(v["bars"]),
                source=v["source"],
                latency=v["latency_ms"],
                stats=v["stats"],
            )
            for a, v in data["feeds"].items()
        },
    )


def progress(hub, store):
    from .experts import progress as calculate

    now = time.monotonic()
    with hub.progress_lock:
        assets = hub.assets
        cached = hub.progress_cache
        if cached and cached[0] == assets and now - cached[1] < 30:
            return cached[2]
        with store.tx(False) as db:
            result = calculate(db, assets, time.time())
        hub.progress_cache = assets, now, result
        return result
