"""Public metadata versus paired book snapshots, no worker or user database."""

import sys, time, json
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

sys.path.append(str(Path(__file__).resolve().parents[1]))
from practice.market import GAMMA, CLOB, get, contract, array


def sample(asset):
    t = time.time()
    start = int(t) // 300 * 300
    raw = get(GAMMA + f"{asset}-updown-5m-{start}")
    m = contract(raw, asset, start)
    g = float(
        array(raw["outcomePrices"])[
            [i.lower() for i in array(raw["outcomes"])].index("up")
        ]
    )
    updated = datetime.fromisoformat(
        raw["updatedAt"].replace("Z", "+00:00")
    ).timestamp()
    t1 = time.time()
    with ThreadPoolExecutor(2) as pool:
        pair = list(
            pool.map(lambda token: get(CLOB + "book?token_id=" + token), [m.up, m.down])
        )
    now = time.time()
    data = dict(
        slug=m.slug,
        ts=round(now, 3),
        gamma=g,
        metadata_age=round(now - updated, 2),
        gamma_ms=round((t1 - t) * 1000),
        pair_ms=round((now - t1) * 1000),
    )
    for side, b, token in zip(["up", "down"], pair, [m.up, m.down]):
        assert b["market"] == m.cid and b["asset_id"] == token
        bids = [float(x["price"]) for x in b["bids"]]
        asks = [float(x["price"]) for x in b["asks"]]
        data[side] = dict(
            age=round(now - int(b["timestamp"]) / 1000, 3),
            minimum=b["min_order_size"],
            bid=max(bids, default=None),
            ask=min(asks, default=None),
            nb=len(bids),
            na=len(asks),
            bids_asc=sorted(bids) == bids,
            asks_desc=sorted(asks, reverse=True) == asks,
        )
        if side == "up" and bids and asks:
            data["difference"] = round(abs(g - (max(bids) + min(asks)) / 2), 5)
    return data


if __name__ == "__main__":
    for i in range(10):
        t = time.monotonic()
        with ThreadPoolExecutor(3) as pool:
            for f in [pool.submit(sample, a) for a in ("btc", "eth", "sol")]:
                try:
                    print(json.dumps(f.result(), default=str), flush=True)
                except Exception as e:
                    print(json.dumps({"error": type(e).__name__}), flush=True)
        if i < 9:
            time.sleep(max(0, 5 - (time.monotonic() - t)))
