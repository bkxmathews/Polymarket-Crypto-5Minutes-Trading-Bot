"""Prequential estimates using only previously settled, comparable simulations.

Wilson limits are descriptive. Trades can be dependent and regime shifts matter.
No estimates are available before chronological training and validation.
"""

from decimal import Decimal as D


def wilson(wins, n):
    p = D(wins) / n
    z = D("1.96")
    r = z * z / n
    margin = z * (p * (1 - p) / n + r / (4 * n)).sqrt()
    return (p + r / 2 - margin) / (1 + r), (p + r / 2 + margin) / (1 + r)


def estimate(db, asset, side, cap, fee, as_of):
    # Group similar executable prices. Never condition on the current result.
    history = []
    for row in db.execute(
        """select o.start,o.cap,r.at,r.winner
        from orders o join results r using(id)
        where o.asset=? and o.side=? and r.at<? and o.start+300<?
        order by o.start""",
        (asset, side, as_of, as_of),
    ):
        if abs(D(row["cap"]) - cap) <= D(".05"):
            history.append(row)
    history = history[-400:]
    if len(history) < 120:
        return {"samples": len(history)}
    # Hold out the last 40 comparable outcomes. Purge overlapping training labels.
    validation = history[-40:]
    train = [r for r in history[:-40] if r["at"] < validation[0]["start"]]
    if len(train) < 80:
        return {"samples": len(history)}
    wins = sum(r["winner"] == side for r in train)
    p = D(wins) / len(train)
    lower, upper = wilson(wins, len(train))
    observed = sum(r["winner"] == side for r in validation)
    vlo, vhi = wilson(observed, len(validation))
    cost = cap + fee * cap * (1 - cap)
    return dict(
        samples=len(history),
        training=len(train),
        validation=len(validation),
        frequency=p,
        validation_frequency=D(observed) / len(validation),
        expected_per_share=p - cost,
        lower_edge=min(vlo, lower) - cost,
        stable=max(vlo, lower) <= min(vhi, upper),
    )
