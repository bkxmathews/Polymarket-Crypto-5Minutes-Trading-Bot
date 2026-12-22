"""Read-only local strict-TLS sampling of the already running practice service."""

from collections import Counter, defaultdict
import json
from pathlib import Path
import sys
import time
from types import SimpleNamespace

sys.path.append(str(Path(__file__).resolve().parents[1]))
from practice import access, health, feeds


def measure(probe, seconds, interval=5, hook=None):
    start = last = time.monotonic()
    previous = None
    attempts = 0
    errors = Counter()
    modes = Counter()
    states = defaultdict(Counter)
    resources = []
    latency = []
    latest = None
    while True:
        attempts += 1
        current = None
        try:
            response = probe.check(diagnostic=True)
            modes[response["mode"]] += 1
            latency.append(response["ms"])
            current = latest = response["ingestion"]
            resources.append(current["resources"])
        except (OSError, ValueError, KeyError) as exc:
            errors[type(exc).__name__] += 1
        now = time.monotonic()
        if previous:
            for a, v in previous["assets"].items():
                states[a][v["quality"]] += min(1.5 * interval, now - last)
        previous = current
        last = now
        if hook:
            hook()
        if now - start >= seconds:
            break
        time.sleep(max(0, min(start + seconds, now + interval) - time.monotonic()))
    duration = last - start
    windows = {}
    for a, count in states.items():
        observed = sum(count.values())
        windows[a] = dict(
            seconds={k: round(v, 2) for k, v in count.items()},
            observed_s=round(observed, 2),
            unknown_s=round(duration - observed, 2),
            fraction=count["OK"] / observed if observed else None,
            fraction_total=count["OK"] / duration,
        )
    peaks = {}
    for k in ("threads", "rss_kib", "native_threads"):
        values = [r[k] for r in resources if r.get(k) is not None]
        if values:
            peaks[k] = dict(first=values[0], last=values[-1], peak=max(values))
    pids = sorted({r["pid"] for r in resources})
    cpu = (
        resources[-1]["cpu_s"] - resources[0]["cpu_s"]
        if len(pids) == 1 and len(resources) > 1
        else None
    )
    return dict(
        duration_s=duration,
        attempts=attempts,
        pids=pids,
        errors=errors,
        modes=modes,
        https_ms=feeds.percentiles(latency),
        resources=peaks,
        cpu_s=cpu,
        windows=windows,
        latest=latest,
    )


def main():
    root = Path.home() / ".poly-practice"
    profile, folder = access._profile(root)
    if not (root / "health.key").is_file():
        raise SystemExit("Chave local ausente")
    probe = health.Probe(
        root,
        SimpleNamespace(address=profile["address"], ca=folder / "practice-ca.crt"),
        8501,
    )
    seconds = int(sys.argv[1]) if len(sys.argv) > 1 else 600
    if not 600 <= seconds <= 86400:
        raise SystemExit("Use 600 a 86400 segundos")
    report = measure(probe, seconds)
    print(json.dumps(report, indent=2, allow_nan=False))
    if not report["windows"]:
        raise SystemExit("Sem coletas. Verifique PAUSE e HTTPS.")


if __name__ == "__main__":
    main()
