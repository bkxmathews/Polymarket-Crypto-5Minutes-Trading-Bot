"""Choose a public Binance data layout, effective on next service start."""

import argparse
import os
from pathlib import Path
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("channel", choices=("aggTrade", "trade"))
    parser.add_argument("layout", choices=("multiplex", "split"))
    args = parser.parse_args()
    root = Path.home() / ".poly-practice" / "stream"
    if not (root / "enabled").is_file():
        raise SystemExit(
            "WebSocket não habilitado. Confira o pacote e o marcador enabled."
        )
    target = root / "profile"
    with tempfile.NamedTemporaryFile(mode="w", dir=root, delete=False) as f:
        f.write(f"{args.channel} {args.layout}\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, target)
    print("Próxima inicialização", target.read_text().strip())


if __name__ == "__main__":
    main()
