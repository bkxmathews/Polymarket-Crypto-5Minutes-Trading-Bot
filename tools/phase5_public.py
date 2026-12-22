"""Read-only public sample of Gamma, both CLOB metadata forms and both books."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import time

sys.path.append(str(Path(__file__).resolve().parents[1]))
from practice.market import get, contract, book, ASSETS, GAMMA, CLOB


def sample(asset):
    slug = f"{asset}-updown-5m-{start}"
    out = dict(slug=slug)
    try:
        raw = get(GAMMA + slug)
        m = contract(raw, asset, start)
        c = get(CLOB + "markets/" + m.cid)
        v = get(CLOB + "clob-markets/" + m.cid)
        out.update(
            condition=m.cid,
            gamma_min=raw["orderMinSize"],
            clob_min=c["minimum_order_size"],
            mos=v["mos"],
            gamma_tick=raw["orderPriceMinTickSize"],
            clob_tick=v["mts"],
            rate=m.fee,
            fee_data=v["fd"],
            tokens_match=len(v["t"]) == 2
            and {t["o"].upper(): t["t"] for t in v["t"]} == {"UP": m.up, "DOWN": m.down}
            and v["c"] == c["condition_id"] == m.cid
            and c["market_slug"] == slug,
        )
        for side in ("UP", "DOWN"):
            try:
                b = book(m, side)
                out[side] = dict(
                    ask=b.asks[0][0],
                    bid=b.bids[0][0],
                    stamp=b.stamp,
                    minimum=b.minimum,
                    tick=b.tick,
                )
            except Exception as exc:
                out[side] = dict(error=str(exc)[:120])
    except Exception as exc:
        out["error"] = str(exc)[:120]
    return out


if __name__ == "__main__":
    start = int(time.time() // 300) * 300
    with ThreadPoolExecutor(4) as pool:
        print(
            json.dumps(
                list(pool.map(sample, ASSETS)),
                indent=2,
                default=str,
                ensure_ascii=False,
            )
        )
