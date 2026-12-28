"""Only entry point. No environment plugins or site packages."""

import os
import signal
import sys
from pathlib import Path

if __name__ == "__main__":
    if not (sys.flags.isolated and sys.flags.no_site) or len(sys.argv) != 1:
        raise SystemExit("Use python -I -S run.py sem argumentos")
    os.umask(0o077)
    early = 0

    def stop(signum, _frame):
        global early
        early = signum

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    if hasattr(signal, "SIGUSR1"):
        signal.signal(signal.SIGUSR1, signal.SIG_IGN)
    # SIGTERM received while Python is asleep/in a restarted syscall must
    # also reach the supervisor. This pipe is independent of the progress queue.
    if "PRACTICE_WAKE" in os.environ:
        wake_fd = int(os.environ.pop("PRACTICE_WAKE"))
        os.set_inheritable(wake_fd, False)
        signal.set_wakeup_fd(wake_fd, warn_on_full_buffer=False)
    sys.path.append(str(Path(__file__).resolve().parent))
    from practice import lifecycle

    def failed(kind, error, trace):
        lifecycle.note("WORKER_FAILURE", exc=error)
        print("Falha do worker. Consulte os registros locais S3.", file=sys.stderr)

    sys.excepthook = failed
    try:
        lifecycle.bootstrap(lambda: early)
    except lifecycle.Cancelled:
        lifecycle.current.finish("BEFORE_STORE")
        raise SystemExit(0)

    from practice.web import serve

    serve()
