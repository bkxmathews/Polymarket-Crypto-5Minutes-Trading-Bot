"""Prospective logistic corrections to public odds, using only earlier official labels."""

import math
import json
from decimal import Decimal as D
from .evaluation import wilson

VERSION = "residual-logit-1"
TRAIN = 120
VALID = 60


def vector(f, chart, prior):
    def clip(x, scale=1):
        return max(-1.0, min(1.0, float(x or 0) * scale))

    x = [
        1.0,
        clip(prior - D(".5"), 2),
        clip(f["momentum"], 4),
        clip(f["imbalance"]),
        clip(f["rms"], 10),
        clip(f["acceleration"], 50),
        clip(f["remaining"] / 150 - 1),
        clip(f["spread"], 10),
    ]
    for frame in chart["charts"].values():
        ema = frame["ema"]
        x.extend(
            [
                float(ema is not None),
                clip(prior - ema, 5) if ema is not None else 0.0,
                clip(frame["atr"], 10),
                clip(frame["rsi"] / 50 - 1) if frame["rsi"] is not None else 0.0,
            ]
        )
    x.extend(
        [
            clip(chart["distance"], 100),
            float(chart["distance"] is not None),
            clip(chart["flow"]),
            float(chart["flow"] is not None),
        ]
    )
    return x


def probability(w, x, prior):
    score = math.log(prior / (1 - prior)) + sum(
        a * b for a, b in zip(w, x, strict=True)
    )
    return 1 / (1 + math.exp(-max(-20, min(20, score))))


def train(rows, online):
    w = [0.0] * len(rows[0][0])
    if online:
        for i, (x, prior, y) in enumerate(rows):
            error = y - probability(w, x, prior)
            step = 0.12 / math.sqrt(1 + i / 50)
            w = [a + step * (error * b - 0.02 * a) for a, b in zip(w, x)]
    else:
        for _ in range(16):
            grad = [0.0] * len(w)
            for x, prior, y in rows:
                error = y - probability(w, x, prior)
                for j, b in enumerate(x):
                    grad[j] += error * b
            w = [a + 0.55 * (g / len(rows) - 0.02 * a) for a, g in zip(w, grad)]
    return w


def history(db, m, horizon, now):
    rows = db.execute(
        """select s.start,s.at,s.x,s.prior,o.observed,o.winner from lab_samples s
        join outcomes o using(cid) where s.asset=? and s.version=? and s.horizon=? and s.start<?
        and s.at>=s.start and s.at<s.start+300 and o.observed>=s.start+300 and o.observed<?
        and s.cid!=? order by s.start desc limit 540""",
        (m.asset, VERSION, horizon, m.start, now, m.cid),
    ).fetchall()[::-1]
    val = rows[-VALID:]
    past = [r for r in rows[:-VALID] if r["observed"] < val[0]["start"]]

    def parse(r):
        return json.loads(r["x"]), float(r["prior"]), int(r["winner"] == "UP")

    return list(map(parse, past)), list(map(parse, val))


def fit(past, val):
    result = dict(train=len(past), validation=len(val), version=VERSION)
    if len(past) < TRAIN or len(val) != VALID:
        return result
    base = sum((p - y) ** 2 for _, p, y in val) / VALID
    models = {}
    for name in ("batch", "sgd"):
        w = train(past, name == "sgd")
        preds = [(probability(w, x, p), y) for x, p, y in val]
        models[name] = dict(
            weights=w,
            brier=sum((p - y) ** 2 for p, y in preds) / VALID,
            validation=preds,
        )
    return dict(result, models=models, baseline=base)


def predict(model, x, prior):
    out = {k: v for k, v in model.items() if k != "models"}
    out.update(ready=False, reason="Treino ou validação insuficiente", predictions={})
    if "models" not in model:
        return out
    preds = out["predictions"]
    for name, item in model["models"].items():
        preds[name] = dict(
            up=probability(item["weights"], x, float(prior)),
            validation_brier=item["brier"],
        )
    # Fixed equal weights. Never tune against prospective test results.
    p = sum(v["up"] for v in preds.values()) / 2
    pairs = [
        ((a + b) / 2, y)
        for (a, y), (b, _) in zip(
            model["models"]["batch"]["validation"], model["models"]["sgd"]["validation"]
        )
    ]
    brier = sum((q - y) ** 2 for q, y in pairs) / VALID
    near = [y for q, y in pairs if int(q * 5) == int(p * 5)]
    out.update(
        up=D(str(p)),
        down=1 - D(str(p)),
        calibration_n=len(near),
        validation_brier=brier,
    )
    if len(near) < 15:
        return dict(out, reason="Calibração local insuficiente")
    lo, hi = wilson(sum(near), len(near))
    out.update(low=min(lo, out["up"]), high=max(hi, out["up"]))
    if brier >= model["baseline"] or not lo <= out["up"] <= hi:
        return dict(out, reason="Validação inferior ao consenso ou mal calibrada")
    return dict(out, ready=True, reason="Validação temporal e calibração compatíveis")
