"""Сигнал до исхода и разовое сравнение пакетов по R137"""

import csv
import json
from pathlib import Path
from math import fsum, log1p
import sys
import numpy as np

P = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(P.parent))
from r137 import feed
from r137.results.astra.api import certificate
from r137.results.sol_1.api import structure
from r137.results.sol_2.api import outcome
from r137.results.sol_3.api import funding, required
from r137.results.sol_4.api import limits

EPS = feed.TOL
DELTA = 1e4 * log1p(0.005) / 12


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def before(s):
    if s["end"] > feed.STRICT_END:
        return None
    prepared = {}
    for (name, mode), plans in s["plans"].items():
        cert = certificate(s, name, mode)
        require(
            cert["upper"] - cert["lower"] <= EPS
            and cert["lower"] - EPS <= plans["retain"]["F"] <= cert["upper"] + EPS,
            "Оптимум",
        )
        for method, plan in plans.items():
            pos = structure(s, name, mode, method)
            cash = funding(s, name, mode, method)
            bound = limits(s, name, mode, method)["joint_limit"]
            require(
                abs(pos["kept"] + pos["bought"] - plan["F"]) <= EPS
                and abs(pos["turnover"] - plan["turn"]) <= EPS,
                "Состав",
            )
            require(
                min(cash["free"], cash["pending"]) >= -EPS
                and abs(cash["free"] + cash["pending"] + plan["F"] - plan["A"]) <= EPS,
                "Оплата",
            )
            # Разность ставок переводим в доли входящего капитала через объем сделок
            slope = (1 + feed.FEE) * plan["B"] + (1 - feed.FEE) * plan["S"]
            require(max(0.0, feed.SHIFT - bound) * slope <= EPS, "Цена")
            prepared[name, mode, method] = dict(
                F=plan["F"],
                A=plan["A"],
                turn=pos["turnover"],
                slope=slope,
                limit=bound,
                kept=pos["kept"],
            )
    return prepared, required(s, "robust")


def interval(values, indices):
    x = np.asarray(values) * 1e4
    samples = x[indices].mean(axis=1)
    lo, hi = np.quantile(samples, [0.025, 0.975])
    return dict(mean=float(x.mean()), lower=float(lo), upper=float(hi))


def verdict(investment, growth, controls):
    positive = lambda q: q["mean"] >= DELTA and q["lower"] > 0
    return dict(
        develop=investment["lower"] > 0 and growth["lower"] > -DELTA,
        growth=positive(growth),
        ml=all(positive(q) for q in controls),
    )


def run(root):
    months = []
    needs = []
    packets = late = 0
    for s, observed, r in feed.walk(root, before):
        if observed is None:
            late += 1
            continue
        data, fraction = observed
        require(fraction is not None, "Недостаточность поступлений")
        needs.append(fraction)
        packets += len(data)
        for key, row in data.items():
            x = outcome(s, r, *key)
            require(x["growth"] is not None, "UNKNOWN на строгом участке")
            row.update(x)
        months.append(data)
    n = len(months)
    require((n, late, packets) == (270, 30, 8100), "Поддержка")
    idx = np.random.default_rng(1729).integers(0, n, (10000, n // 6))
    idx = ((idx[:, :, None] + np.arange(6)) % n).reshape(10000, n)

    def series(method, name="robust", mode="delayed"):
        return [r[name, mode, method] for r in months]

    def delta(l, r, metric):
        return [a[metric] - b[metric] for a, b in zip(l, r, strict=True)]

    def avg(v):
        return fsum(v) * 1e4 / n

    keep, ray, pair = map(series, ("retain", "radial", "matched"))
    invest = interval(delta(keep, ray, "F"), idx)
    growth = interval(delta(keep, ray, "growth"), idx)
    controls = {
        k: interval(delta(keep, series("retain", k), "growth"), idx)
        for k in ("history", "half")
    }
    with (P / "results/sol_2/output/intervals.csv").open() as f:
        d = {
            (r["target"], r["metric"]): r
            for r in csv.DictReader(f)
            if r["block_months"] == "6"
            and r["mode"] == "delayed"
            and r["status"] == "OK"
        }
    for k, m, estimate in (
        ("robust", "investment", invest),
        ("robust", "growth", growth),
        *((k, "growth", v) for k, v in controls.items()),
    ):
        for edge in ("lower", "upper"):
            require(
                abs(estimate[edge] - float(d[k, m][edge + "_bps"])) < 1e-6,
                "Парный интервал",
            )
    diff = delta(keep, ray, "F")
    require(
        min(diff) >= -EPS and max(map(abs, delta(pair, ray, "F"))) <= EPS,
        "Сравнение экспозиции",
    )
    matched = avg(delta(pair, ray, "multiplier"))
    extra = avg(delta(keep, pair, "multiplier"))
    require(
        abs(matched + extra - avg(delta(keep, ray, "multiplier"))) < 1e-8, "Разложение"
    )
    return dict(
        strict=n,
        excluded_late=late,
        packets=packets,
        criterion_bp=DELTA,
        decision=verdict(invest, growth, controls.values()),
        growth_bp=growth,
        investment_bp=invest,
        investment_above_tolerance=sum(v > EPS for v in diff),
        controls_bp=controls,
        matched_turnover_bp=avg(delta(pair, ray, "turn")),
        matched_multiplier_bp=matched,
        matched_cost_saving_bp=avg(delta(pair, ray, "A")),
        extra_multiplier_bp=extra,
        required_months=sum(v > 0 for v in needs),
        required_mean=fsum(needs) / n,
        immediate_growth_bp=avg(
            delta(
                series("retain", mode="available"),
                series("radial", mode="available"),
                "growth",
            )
        ),
        waiting_loss_bp=avg(delta(series("retain", mode="available"), keep, "F")),
        investment_levels_bp={
            key: avg([x["F"] for x in series(key)]) for key in feed.METHODS
        },
    )


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), indent=2, sort_keys=True, allow_nan=False))
