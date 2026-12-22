"""Compare clock scheduling on F6.1 and F6.2 with identical slow feed fixtures."""

import json
import sys
import threading
import time
from unittest.mock import patch
from tests import soak62
from practice import feeds


# Run in a separate process. Same wire format and offered rate on both revisions.
class FourActive(soak62.Trades):
    def recv(self, timeout):
        while True:
            frame = super().recv(timeout)
            if self.i % 7 in (1, 2, 3, 4):
                return frame


def run(seconds):
    times = []
    starts = []
    native = threading.Thread.start

    def start(thread):
        starts.append(thread.name)
        return native(thread)

    browsers = []

    class Observer(soak62.Browser):
        def __init__(self, *args):
            super().__init__(*args)
            browsers.append(self)

    original = soak62.fetch

    def fetch(url):
        if url == feeds.BASE + "time":
            times.append(time.monotonic())
            return original(url)
        time.sleep(3)
        raise TimeoutError()

    def measure(probe, seconds, interval, hook):
        begin = time.monotonic()
        cpu = time.process_time()
        hits = []
        peak = 0
        while time.monotonic() - begin < seconds:
            assert probe.check()["mode"] == "PAUSE"
            hook()
            b = browsers[0]
            data = json.loads(b.request("/agents")[1])
            hits.append(sum(v["usable"] for v in data["feeds"].values()))
            peak = max(peak, threading.active_count())
            time.sleep(interval)
        return dict(
            elapsed=time.monotonic() - begin,
            cpu_s=time.process_time() - cpu,
            peak_sampled_threads=peak,
            thread_starts=len(starts),
            clock_s=[round(t - begin, 2) for t in times],
            usable_per_sample=hits,
            queue_peak=data["queue_peak"],
        )

    with (
        patch.object(soak62, "Browser", Observer),
        patch.object(soak62, "measure", measure),
        patch.object(soak62, "Trades", FourActive),
        patch.object(soak62, "fetch", fetch),
        patch.object(threading.Thread, "start", start),
    ):
        return soak62.run(seconds)


if __name__ == "__main__":
    print(json.dumps(run(int(sys.argv[1])), indent=2))
