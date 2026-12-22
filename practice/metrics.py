"""Prospective, paired scores. Profit comes only from recorded shadow fills."""

from collections import Counter, defaultdict
import json
import math
from .capital import flows, positions, INITIAL
from .paper import ARMS
from .learning import VERSION


def mean(total, n):
    return total / n if n else None


class Portfolio:
    def __init__(self):
        self.states = Counter()
        self.fees = self.filled = self.hits = self.known = self.expected_n = 0
        self.expected = 0.0
        self.delays = []
        self.net = []
        self.cashflows = []

    def add(self, r):
        self.states[r["state"]] += 1
        if not r["qty"]:
            return
        self.filled += 1
        self.fees += r["fees"] + r["sale_fee"]
        self.delays.append((r["filled"] - r["at"]) * 1000)
        if r["winner"]:
            self.known += 1
            self.hits += r["winner"] == r["side"]
        delta = list(flows(r))
        self.cashflows.extend(delta)
        if r["winner"] or r["sold"] == r["qty"]:
            self.net.append(sum(y for _, y in delta))
        if r["strategy"] in ("adaptive", "phase5", "phase6"):
            p = float(
                json.loads(r["reason"])["evidence"]["prediction"][r["side"].lower()]
            )
            self.expected += p * r["qty"] - r["spent"]
            self.expected_n += 1

    def summarize(self):
        n = len(self.net)
        count = sum(self.states.values())
        gain = sum(v for v in self.net if v > 0)
        loss = -sum(v for v in self.net if v < 0)
        capital = peak = INITIAL
        dd = 0
        for _, delta in sorted(self.cashflows):
            capital += delta
            peak = max(peak, capital)
            dd = max(dd, peak - capital)
        avg = mean(gain - loss, n)
        sd = (
            math.sqrt(sum((i - avg) ** 2 for i in self.net) / (n - 1))
            if n >= 30
            else None
        )
        return dict(
            orders=count,
            states=dict(self.states),
            filled=self.filled,
            closed=n,
            fill_rate=mean(self.filled, count),
            realized_micro=capital - INITIAL,
            mean_net_micro=avg,
            gross_gain_micro=gain,
            gross_loss_micro=loss,
            hold_ev_at_fill_micro=mean(self.expected, self.expected_n),
            profit_factor=gain / loss if loss else None,
            net_over_std=avg / sd if sd else None,
            max_drawdown_micro=dd,
            fees_micro=self.fees,
            mean_fill_delay_ms=mean(sum(self.delays), len(self.delays)),
            directional_accuracy=mean(self.hits, self.known),
            resolved=self.known,
        )


class Score:
    def __init__(self):
        self.n = self.hits = self.directional = self.square = 0
        self.bins = defaultdict(lambda: [0, 0.0, 0])

    def add(self, p, y):
        self.n += 1
        self.square += (p - y) ** 2
        self.directional += p != 0.5
        self.hits += p != 0.5 and (p > 0.5) == bool(y)
        bucket = self.bins[min(9, int(p * 10))]
        bucket[0] += 1
        bucket[1] += p
        bucket[2] += y

    def summary(self):
        return dict(
            n=self.n,
            accuracy=mean(self.hits, self.directional),
            brier=mean(self.square, self.n),
            calibration={
                str(k): dict(n=n, p=p / n, observed=y / n)
                for k, (n, p, y) in self.bins.items()
            },
        )


def compare(db, now):
    portfolios = {}
    from .capital import balance

    start = db.execute(
        """select min(at) from lab_samples where data like '%"phase5":%' and at<=?""",
        (now,),
    ).fetchone()[0]
    comparison = {}
    start6 = db.execute(
        "select min(at) from specialist_samples where at<=?", (now,)
    ).fetchone()[0]
    window6 = {}
    for arm in ARMS:
        window = Portfolio()
        current = Portfolio()
        groups = defaultdict(Portfolio)
        groups["all"]
        for r in positions(db, arm, now):
            if start is not None and r["at"] >= start:
                window.add(r)
            if start6 is not None and r["at"] >= start6:
                current.add(r)
            groups["all"].add(r)
            groups[r["asset"]].add(r)
        comparison[arm] = dict(
            window.summarize(), exposure_micro=balance(db, arm, now)["exposure"]
        )
        window6[arm] = dict(
            current.summarize(), exposure_micro=comparison[arm]["exposure_micro"]
        )
        portfolios[arm] = {key: value.summarize() for key, value in groups.items()}
    scores = defaultdict(Score)
    reasons = Counter()
    decisions = Counter()
    n = trained = resolved = latency = decision_time = 0
    last = {}
    for r in db.execute(
        """select s.data,s.at,s.horizon,s.asset,o.winner from lab_samples s
        left join outcomes o on s.cid=o.cid and o.observed>=s.start+300 and o.observed<=?
        where s.at<=? and s.version=? order by s.at""",
        (now, now, VERSION),
    ):
        data = json.loads(r["data"])
        n += 1
        latency += data["latency_ms"]
        decision_time += data.get("decision_ms", data["latency_ms"])
        p = data["prediction"]
        trained += "up" in p
        reasons[p["reason"]] += 1
        decisions[data["decisions"]["adaptive"]] += 1
        last[r["asset"]] = dict(
            at=r["at"],
            prediction=p,
            signals=data["signals"],
            decisions=data["decisions"],
            offers=data["offers"],
            chart=data["chart"],
            errors=data["errors"],
        )
        if not r["winner"]:
            continue
        resolved += 1
        if "phase5" in data:
            for name, q in (
                ("f5_consensus", data["prior"]),
                ("f5_statistical", data["phase3"]),
            ):
                for group in ("all", r["asset"]):
                    scores[(group, r["horizon"], name)].add(
                        float(q), int(r["winner"] == "UP")
                    )
        if "up" not in p:
            continue
        # All scores below refer to exactly the same later, labeled snapshots.
        values = dict(
            consensus=data["prior"],
            phase3=data["phase3"],
            ensemble=p["up"],
            **{name: v["up"] for name, v in p["predictions"].items()},
        )
        for model, value in values.items():
            for group in ["all", r["asset"]]:
                scores[(group, r["horizon"], model)].add(
                    float(value), int(r["winner"] == "UP")
                )
    table = {}
    for (group, h, name), value in scores.items():
        table.setdefault(group, {}).setdefault(str(h), {})[name] = value.summary()
    return dict(
        model=VERSION,
        samples=n,
        trained_predictions=trained,
        labeled_samples=resolved,
        mean_acquisition_ms=mean(latency, n),
        mean_decision_ms=mean(decision_time, n),
        model_reasons=dict(reasons),
        adaptive_decisions=dict(decisions),
        paired_scores=table,
        shadow=portfolios,
        comparison_since=start,
        f6_since=start6,
        f6_comparison=window6,
        comparison=comparison,
        latest=last,
    )
