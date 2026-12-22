"""Versioned, prospective challenger. No labels are inputs to inference."""

from collections import defaultdict
from decimal import Decimal as D
import json
import math
import time
from . import learning
from .evaluation import wilson

VERSION = "specialists-6.0"
MODELS = {"trend": "logit-batch-1", "flow": "logit-sgd-1", "book": "residual-stump-1"}
SOURCE = "CLOB.closed.tokens.winner"
SCHEMA = """
create table if not exists specialist_samples(
 cid text,asset text,start integer,horizon integer,version text,at real,regime text,
 prior real,x text,report text, primary key(cid,horizon,version));
create index if not exists expert_review on specialist_samples(version,at);
create index if not exists expert_valid on specialist_samples(asset,horizon,version,start) where x is not null;
create index if not exists expert_window on specialist_samples(asset,horizon,version,start);
"""


def features(up, down, feat, feed):
    if not feed["usable"]:
        return None, "unknown"
    bars = feed["bars"][-12:]
    if len(bars) != 12 or any(b[0] - a[0] != 5 for a, b in zip(bars, bars[1:])):
        return None, "unknown"
    closes = [r[4] for r in bars]
    returns = [math.log(b / a) for a, b in zip(closes, closes[1:])]
    rms = math.sqrt(sum(x * x for x in returns) / len(returns))
    ret = math.log(closes[-1] / bars[0][1])
    atr = sum((r[2] - r[3]) / r[4] for r in bars) / len(bars)
    regime = "volatile" if rms > 0.002 else "trend" if abs(ret) > 3 * rms else "range"
    buy, sell, count = [sum(r[i] for r in bars) for i in (5, 6, 7)]
    volume = buy + sell
    if min(volume, count) <= 0:
        return None, "unknown"

    def imbalance(b):
        bid = sum(float(p * q) for p, q in b.bids[:5])
        ask = sum(float(p * q) for p, q in b.asks[:5])
        return (bid - ask) / (bid + ask)

    data = dict(
        trend=dict(
            ret60=ret * 100,
            ret15=sum(returns[-3:]) * 100,
            rms=rms * 100,
            atr=atr * 100,
            acceleration=(returns[-1] - returns[-2]) * 100,
            regime=float(regime == "trend"),
        ),
        flow=dict(
            pressure=(buy - sell) / volume,
            turnover=math.log1p(volume) / 20,
            intensity=math.log1p(count / 60) / 10,
            recent=sum(r[5] + r[6] for r in bars[-3:]) / volume,
        ),
        book=dict(
            up=imbalance(up),
            down=imbalance(down),
            spread=float(feat["spread"]) * 10,
            momentum=float(feat["momentum"]) * 4,
            depth=math.log1p(
                float(
                    feat["ask_volume"]
                    if "ask_volume" in feat
                    else sum(q for _, q in up.asks[:5])
                )
            )
            / 15,
            time_left=feat["remaining"] / 300,
        ),
    )
    if not all(math.isfinite(x) for fields in data.values() for x in fields.values()):
        return None, "unknown"
    return data, regime


def vector(x):
    return [1.0] + [max(-1.0, min(1.0, x[name])) for name in sorted(x)]


def history(db, m, h, now):
    rows = db.execute(
        """select s.start,s.x,s.prior,o.observed,o.winner from specialist_samples s
       join outcomes o using(cid) where s.asset=? and s.horizon=? and s.version=? and s.start+300<=?
       and s.at>=s.start and s.at<s.start+300 and o.observed>=s.start+300 and o.observed<?
       and o.source=? and s.cid<>? and s.x is not null order by s.start desc limit 460""",
        (m.asset, h, VERSION, m.start, now, SOURCE, m.cid),
    ).fetchall()[::-1]
    return tuple(
        [(json.loads(r["x"]), r["prior"], int(r["winner"] == "UP")) for r in part]
        for part in partition(rows)
    )


def partition(rows):
    # Purge labels not yet available at either temporal boundary.
    check = rows[-40:]
    selection = [r for r in rows[:-40] if r["observed"] < check[0]["start"]][-60:]
    train = [r for r in rows if selection and r["observed"] < selection[0]["start"]][
        -360:
    ]
    return train, selection, check


def progress(db, assets, now):
    """Eligible counts for the next fit, independently of the latest inference."""
    items = {}
    for asset in assets:
        windows = items[asset] = []
        for h in range(3):
            rows = db.execute(
                """select s.start,o.observed from specialist_samples s
                join outcomes o using(cid) where s.asset=? and s.horizon=? and s.version=?
                and s.start+300<=? and s.at>=s.start and s.at<s.start+300 and s.x is not null
                and o.source=? and o.observed>=s.start+300 and o.observed<?
                order by s.start desc limit 460""",
                (asset, h, VERSION, int(now // 300) * 300, SOURCE, now),
            ).fetchall()[::-1]
            train, selection, validation = map(len, partition(rows))
            attempts, vectors = db.execute(
                """select count(*),count(x) from specialist_samples
                where asset=? and horizon=? and version=? and start>=? and at>? and at<=?""",
                (asset, h, VERSION, now - 3900, now - 3600, now),
            ).fetchone()
            windows.append(
                dict(
                    horizon=h,
                    eligible=len(rows),
                    train=train,
                    selection=selection,
                    validation=validation,
                    attempts_1h=attempts,
                    vectors_1h=vectors,
                    ready_to_fit=train >= 120 and selection == 60 and validation == 40,
                )
            )
    return dict(at=now, by_asset=items, required=[120, 60, 40])


# Fixed before evaluation. These ablations never influence the execution score.
SIMPLE = {"trend_sign": ("trend", "ret60"), "flow_sign": ("flow", "pressure")}


def sign(x, group, key):
    value = x[group][key]
    return int(value > 0) - int(value < 0)


def simple_fit(train):
    result = {}
    for name, (group, key) in SIMPLE.items():
        if not all(key in x[group] for x, _, _ in train):
            continue
        bins = defaultdict(list)
        for x, _, y in train:
            bins[sign(x, group, key)].append(y)
        result[name] = {k: (1 + sum(v)) / (2 + len(v)) for k, v in bins.items()}
    return result


def stump(rows):
    # One learned split, regularized residuals relative to the contract prior.
    best = (0.0, 0, 0.0, 0.0, 0.0)
    for k in range(1, len(rows[0][0])):
        seq = sorted((x[k], y - p) for x, p, y in rows)
        total = sum(e for _, e in seq)
        left = 0.0
        for i, (threshold, residual) in enumerate(seq[:-1], 1):
            left += residual
            if min(i, len(seq) - i) < 20 or threshold == seq[i][0]:
                continue
            a, b = left / (i + 10), (total - left) / (len(seq) - i + 10)
            gain = left * a + (total - left) * b
            if gain > best[0]:
                best = (gain, k, threshold, a, b)
    return best[1:]


def infer(name, model, x, p):
    values = vector(x[name])
    if name == "book":
        k, t, a, b = model
        return min(0.999999, max(0.000001, p + (a if values[k] <= t else b)))
    return learning.probability(model, values, p)


def scores(pairs):
    n = len(pairs)
    if not n:
        return dict(n=0, brier=None, log_loss=None, calibration=[])
    buckets = defaultdict(list)
    for p, y in pairs:
        buckets[min(9, int(p * 10))].append((p, y))
    return dict(
        n=n,
        brier=sum((p - y) ** 2 for p, y in pairs) / n,
        log_loss=-sum(math.log(max(1e-12, p if y else 1 - p)) for p, y in pairs) / n,
        calibration=[
            dict(
                bin=k,
                n=len(v),
                mean=sum(p for p, _ in v) / len(v),
                rate=sum(y for _, y in v) / len(v),
            )
            for k, v in sorted(buckets.items())
        ],
    )


def interval(p, pairs):
    near = [y for q, y in pairs if int(q * 5) == int(p * 5)]
    lo, hi = wilson(sum(near), len(near)) if near else (D(0), D(1))
    return len(near), lo, hi


def fit(train, selection, check):
    state = dict(
        train=len(train), selection=len(selection), validation=len(check), models={}
    )
    if len(train) < 120 or len(selection) != 60 or len(check) != 40:
        return state
    base = scores([(p, y) for _, p, y in selection])
    state["simple"] = simple_fit(train)
    gains = {}
    for name in MODELS:
        started = time.perf_counter_ns()
        rows = [(vector(x[name]), p, y) for x, p, y in train]
        model = stump(rows) if name == "book" else learning.train(rows, name == "flow")
        test = scores([(infer(name, model, x, p), y) for x, p, y in selection])
        gains[name] = (
            max(0.0, base["brier"] - test["brier"])
            if test["log_loss"] <= base["log_loss"]
            else 0.0
        )
        pairs = [(infer(name, model, x, p), y) for x, p, y in check]
        state["models"][name] = dict(
            model=model,
            pairs=pairs,
            selection_brier=test["brier"],
            validation=scores(pairs),
            fit_us=(time.perf_counter_ns() - started) // 1000,
        )
    mass = sum(gains.values())
    state["weights"] = {k: g / mass if mass else 0 for k, g in gains.items()}
    state["baseline"] = scores([(p, y) for _, p, y in check])
    if mass:
        pairs = [
            (
                sum(
                    w * state["models"][k]["pairs"][i][0]
                    for k, w in state["weights"].items()
                ),
                y,
            )
            for i, (_, _, y) in enumerate(check)
        ]
        state.update(pairs=pairs, score=scores(pairs))
    return state


def predict(state, x, prior, at):
    report = dict(
        version=VERSION,
        at=at,
        train=state["train"],
        selection=state["selection"],
        validation=state["validation"],
        prior=prior,
        validated=False,
        ready=False,
        reason="Amostra temporal insuficiente",
        agents={},
    )
    for name, version in MODELS.items():
        started = time.perf_counter_ns()
        agent = report["agents"][name] = dict(
            version=version,
            inputs=x[name] if x else None,
            weight=0,
            status="WARMUP" if x else "NO_DATA",
        )
        if x and name in state["models"]:
            model = state["models"][name]
            prob = infer(name, model["model"], x, float(prior))
            n, lo, hi = interval(prob, model["pairs"])
            weight = state["weights"][name]
            agent.update(
                status="SCORED",
                up=prob,
                down=1 - prob,
                local_n=n,
                low=lo,
                high=hi,
                weight=weight,
                contribution=weight * prob,
                selection_brier=model["selection_brier"],
                validation=model["validation"],
                fit_us=model["fit_us"],
            )
        agent["inference_us"] = (time.perf_counter_ns() - started) // 1000
    if not x:
        return dict(report, reason="Fonte ou candles insuficientes")
    if not state["models"]:
        return report
    report["simple"] = {
        name: bins.get(sign(x, *SIMPLE[name]), float(prior))
        for name, bins in state.get("simple", {}).items()
    }
    report["baseline"] = state["baseline"]
    if "pairs" not in state:
        return dict(report, reason="Sem ganho na seleção")
    prob = sum(v["contribution"] for v in report["agents"].values())
    n, lo, hi = interval(prob, state["pairs"])
    value = D(str(prob))
    score = state["score"]
    baseline = state["baseline"]
    beats = (
        score["brier"] < baseline["brier"] and score["log_loss"] < baseline["log_loss"]
    )
    valid = beats and n >= 15 and lo <= value <= hi
    return dict(
        report,
        up=value,
        down=1 - value,
        low=lo,
        high=hi,
        local_n=n,
        validated=valid,
        ready=valid,
        model_brier=score["brier"],
        market_brier=baseline["brier"],
        beats_market=beats,
        score=score,
        reason="Validação aprovada"
        if valid
        else "Sem ganho na validação ou calibração local insuficiente",
    )


def prospective(db, now):
    groups = defaultdict(list)
    paired_blocks = defaultdict(lambda: defaultdict(list))
    individual = defaultdict(list)
    for r in db.execute(
        """select s.start,s.asset,s.horizon,s.regime,s.prior,s.report,o.winner from specialist_samples s join outcomes o using(cid)
       where s.version=? and s.at>=s.start and s.at<s.start+300 and s.at<=? and o.observed<=? and o.observed>=s.start+300 and o.source=? and s.at<o.observed
       order by s.at desc limit 5000""",
        (VERSION, now, now, SOURCE),
    ):
        report = json.loads(r["report"])
        p = report["prediction"]
        key = f"{r['asset']}/{r['horizon']}/{r['regime']}"
        # Score trained specialists even if all selection weights were zero.
        for name, agent in p.get("agents", {}).items():
            if "up" in agent:
                individual[key, name].append(
                    (float(agent["up"]), int(r["winner"] == "UP"))
                )
        if "up" not in p:
            continue
        for name, value in dict(
            champion=report["champion"],
            consensus=r["prior"],
            ensemble=p["up"],
            **{k: a["up"] for k, a in p["agents"].items()},
        ).items():
            groups[key, name].append((float(value), int(r["winner"] == "UP")))
        # Keep historical pre-ablation rows out of the new matched comparison.
        if set(p.get("simple", {})) == set(SIMPLE):
            y = int(r["winner"] == "UP")
            for name, value in dict(
                consensus=r["prior"],
                f5=report["champion"],
                ensemble=p["up"],
                **p["simple"],
                **{k: a["up"] for k, a in p["agents"].items()},
            ).items():
                paired_blocks[key, name][r["start"] // 3600].append(
                    (float(value), float(r["prior"]), y)
                )
    comparison = {}
    for (key, name), blocks in paired_blocks.items():
        entries = [row for block in blocks.values() for row in block]
        stats = scores([(q, y) for q, _, y in entries])
        delta = sum((q - y) ** 2 - (ref - y) ** 2 for q, ref, y in entries) / len(
            entries
        )
        ci = None
        n = len(blocks)
        if n >= 20:
            residuals = [
                sum((q - y) ** 2 - (ref - y) ** 2 - delta for q, ref, y in block)
                for block in blocks.values()
            ]
            margin = (
                1.96
                * math.sqrt(n / (n - 1) * sum(v * v for v in residuals))
                / len(entries)
            )
            ci = [delta - margin, delta + margin]
        comparison.setdefault(key, {})[name] = dict(
            stats, delta_brier=delta, hours=n, approx_ci95=ci
        )
    table = {}
    for (key, name), pairs in groups.items():
        table.setdefault(key, {})[name] = scores(pairs)
    all_scored = {}
    for (key, name), pairs in individual.items():
        all_scored.setdefault(key, {})[name] = scores(pairs)
    return dict(
        version=VERSION,
        champion="limit-ev-5",
        promotion=False,
        paired=table,
        individual=all_scored,
        matched62=comparison,
    )
