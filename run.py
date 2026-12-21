"""Only entry point. No environment plugins or site packages."""

import sys
from pathlib import Path

if __name__ == "__main__":
    if not (sys.flags.isolated and sys.flags.no_site) or len(sys.argv) != 1:
        raise SystemExit("Use python -I -S run.py sem argumentos")
    sys.path.append(str(Path(__file__).resolve().parent))
    from practice.web import serve

    serve()
