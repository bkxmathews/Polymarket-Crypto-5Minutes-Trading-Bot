"""Read-only public endpoints. No auth, redirects or order API."""

import json
from contextlib import contextmanager
from .traffic import gate
import re
import time
import urllib.request as http
from urllib.error import HTTPError
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal as D

MAX_AGE = 8
ASSETS = ("btc", "eth", "sol", "xrp", "doge", "hype", "bnb")
CLOB = "https://clob.polymarket.com/"
GAMMA = "https://gamma-api.polymarket.com/markets/slug/"
EVENTS = "https://gamma-api.polymarket.com/events/slug/"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def number(raw, low=0, high=10**9):
    x = D(str(raw))
    require(
        x.is_finite() and low <= x <= high and x.as_tuple().exponent >= -12,
        "Número inválido",
    )
    return x


class NoRedirect(http.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


@contextmanager
def open_public(req):
    # HTTPError owns a response stream even when open() never enters the with block.
    with gate(req).request():
        try:
            with http.build_opener(NoRedirect).open(req, timeout=4) as response:
                yield response
        except HTTPError as exc:
            exc.close()
            raise


def get(url):
    require(url.startswith((CLOB, GAMMA, EVENTS)), "Origem bloqueada")
    req = http.Request(
        url, headers={"User-Agent": "PolyPractice/2.0", "Cache-Control": "no-cache"}
    )
    with open_public(req) as r:
        return json.loads(r.read(2000000), parse_float=D)


@dataclass(frozen=True)
class Market:
    asset: str
    start: int
    cid: str
    up: str
    down: str
    fee: D

    @property
    def slug(self):
        return f"{self.asset}-updown-5m-{self.start}"

    def token(self, side):
        return {"UP": self.up, "DOWN": self.down}[side]


def array(v):
    return json.loads(v) if isinstance(v, str) else v


def contract(m, asset, start):
    require(
        asset in ASSETS
        and start % 300 == 0
        and m["slug"] == f"{asset}-updown-5m-{start}",
        "Contrato incorreto",
    )
    if m.get("eventStartTime"):
        opening = datetime.fromisoformat(m["eventStartTime"].replace("Z", "+00:00"))
        require(opening.tzinfo and opening.timestamp() == start, "Abertura divergente")
    end = datetime.fromisoformat(m["endDate"].replace("Z", "+00:00"))
    require(end.tzinfo and end.timestamp() == start + 300, "Janela incorreta")
    require(
        m["active"] is True
        and m["closed"] is False
        and m["acceptingOrders"] is True
        and m["enableOrderBook"] is True
        and not m.get("archived"),
        "Mercado fechado",
    )
    labels = [x.upper() for x in array(m["outcomes"])]
    ids = array(m["clobTokenIds"])
    require(
        sorted(labels) == ["DOWN", "UP"]
        and len(ids) == len(set(ids)) == 2
        and all(re.fullmatch(r"[0-9]{1,80}", x) for x in ids),
        "Par inválido",
    )
    require(re.fullmatch(r"0x[a-fA-F0-9]{64}", m["conditionId"]), "Condição inválida")
    tokens = dict(zip(labels, ids))
    if m["feesEnabled"] is False:
        rate = D(0)
    else:
        require(
            m["feesEnabled"] is True and m["feeSchedule"]["exponent"] == 1,
            "Taxa desconhecida",
        )
        rate = number(m["feeSchedule"]["rate"], 0, 1)
    return Market(asset, start, m["conditionId"], tokens["UP"], tokens["DOWN"], rate)


@dataclass(frozen=True)
class Book:
    cid: str
    token: str
    stamp: float
    bids: tuple
    asks: tuple
    tick: D
    minimum: D | None = None

    @property
    def mid(self):
        return (self.asks[0][0] + self.bids[0][0]) / 2

    @property
    def spread(self):
        return self.asks[0][0] - self.bids[0][0]

    def verify(self, m, side, now):
        require(self.cid == m.cid and self.token == m.token(side), "Token incorreto")
        age = now - self.stamp
        require(m.start <= now < m.start + 300, f"{side} · janela encerrada ou futura")
        require(
            self.stamp >= m.start,
            f"{side} · livro anterior à abertura ({self.stamp - m.start:.2f}s)",
        )
        require(
            -1 <= age <= MAX_AGE,
            f"{side} · idade {age:.2f}s fora de −1 a {MAX_AGE}s · confira o relógio",
        )
        require(
            self.bids and self.asks,
            f"{side} · lado vazio · {len(self.bids)} compras / {len(self.asks)} vendas",
        )
        require(
            self.spread > 0,
            f"{side} · livro cruzado ou travado · bid {self.bids[0][0]} ≥ ask {self.asks[0][0]}",
        )


def book(m, side, raw=None, now=None):
    network = raw is None
    if network:
        raw = get(CLOB + "book?token_id=" + m.token(side))
    tick = number(raw["tick_size"], D(".000001"), D(".1"))
    minimum = (
        number(raw["min_order_size"], D(".000001"))
        if network or "min_order_size" in raw
        else None
    )

    def levels(name):
        rows = [
            (number(i["price"], tick, 1 - tick), number(i["size"], D(".000001")))
            for i in raw[name]
        ]
        require(
            len({p for p, q in rows}) == len(rows)
            and all(p % tick == 0 for p, q in rows),
            "Níveis inválidos",
        )
        return tuple(sorted(rows, reverse=name == "bids"))

    b = Book(
        raw["market"],
        raw["asset_id"],
        int(raw["timestamp"]) / 1000,
        levels("bids"),
        levels("asks"),
        tick,
        minimum,
    )
    try:
        b.verify(m, side, time.time() if now is None else now)
    except ValueError as exc:
        exc.snapshot = b
        raise
    return b


def discover(asset, now=None):
    require(asset in ASSETS, "Ativo não suportado")
    start = int(time.time() if now is None else now) // 300 * 300
    return contract(get(GAMMA + f"{asset}-updown-5m-{start}"), asset, start)


def winner(m, raw, now):
    require(
        raw["condition_id"] == m.cid and raw["market_slug"] == m.slug,
        "Resolução divergente",
    )
    if now < m.start + 300 or raw["closed"] is not True:
        return None
    rows = raw["tokens"]
    require(
        len(rows) == 2
        and all(
            type(t["winner"]) is bool and m.token(t["outcome"].upper()) == t["token_id"]
            for t in rows
        )
        and len({t["token_id"] for t in rows}) == 2,
        "Par divergente",
    )
    winners = [t["outcome"].upper() for t in rows if t["winner"]]
    return winners[0] if len(winners) == 1 else None
