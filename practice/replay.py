"""Deterministic playback of a single market. Label is never passed into analyze."""

from decimal import Decimal
from .strategy import analyze
from .ledger import levels
from .risk import config
import json
from dataclasses import asdict


def replay(m, frames, policy=analyze, settings=None):
    c = config(settings or {"assets": [m.asset]})
    history = []
    pending = None
    decisions = []
    for now, up, down in frames:
        if pending:
            b = up if pending.side == "UP" else down
            if now - pending.created > 6:
                return decisions, ["EXPIRED", []]
            if now - pending.created < 0.25:
                continue
            b.verify(m, pending.side, now)
            if b.spread > Decimal(str(c["spread"])):
                return decisions, ["CANCELLED", []]
            return decisions, levels(
                dict(
                    budget=pending.budget,
                    cap=pending.cap,
                    market=json.dumps(asdict(m), default=str),
                ),
                b,
            )
        if history and now <= history[-1][0]:
            raise ValueError("Tempo fora de ordem")
        pending, info = policy(m, up, down, list(history), now, c, 0)
        decisions.append((now, info))
        history.append((now, up.mid))
    return decisions, ["PENDING" if pending else "ABSTAIN", []]
