"""Сборка R136 на общей дате без переноса измененных пакетов"""

from pathlib import Path
import csv
import json
from math import fsum, log1p
import sys
import numpy as np

P = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(P.parent))
from r136 import feed
from r136.results.astra.api import certificate
from r136.results.sol_1.api import geometry
from r136.results.sol_2.api import outcome
from r136.results.sol_3.api import funding
from r136.results.sol_4.api import slippage

SHIFT = 0.001
DELTA = log1p(0.005) * 1e4 / 12


def require(test, reason):
    if not test:
        raise ValueError(reason)


def before(s):
    geo = geometry(s)
    cert = certificate(s)
    result = {}
    for rule in feed.RULES:
        funds = funding(s, rule)
        limits = slippage(s, rule)
        tr = funds["buys"] + funds["sales"]
        require(
            abs(tr - geo["floor_turn"] - s["lambdas"][rule] * geo["optional"])
            <= feed.TOL,
            "Оборот",
        )
        require(cert[rule]["regret"] <= cert[rule]["bound"] + feed.TOL, "Оценка потери")
        require(
            abs(funds["cash_after"] + fsum(s["weights"][rule]) + s["t"] * tr - 1)
            <= feed.TOL,
            "Баланс",
        )
        cash = (
            funds["cash_before"] + feed.TOL
            >= (1 + s["t"]) * (1 + SHIFT) * funds["buys"]
        )
        allowed = limits["joint_limit"] >= SHIFT
        result[rule] = dict(
            turn=tr,
            **cert[rule],
            no_receipts=funds["gap"] <= feed.TOL,
            all_sales_stress=allowed,
            buy_cash_stress=cash,
            joint=allowed and cash,
        )
    return result


def interval(a, idx):
    values = np.asarray(a)
    low, high = np.quantile(values[idx].mean(axis=1), [0.025, 0.975])
    return dict(mean=float(values.mean()), lower=float(low), upper=float(high))


def verdict(d):
    def passes(k):
        q = d[k]["growth_bp"]
        return q["lower"] > 0 and q["mean"] >= DELTA

    return dict(
        develop=d["full"]["turnover_bp"]["mean"] < 0
        and d["full"]["growth_bp"]["lower"] > -DELTA,
        ml=passes("history") and passes("half"),
    )


def run(root):
    strict = []
    late = 0
    for s, plan, r in feed.walk(root, before):
        if s["end"] > feed.STRICT_END:
            late += 1
            continue
        for k, m in plan.items():
            closed = outcome(s, r, k)
            require(closed["growth"] is not None, "UNKNOWN на строгом окне")
            require(abs(closed["turnover"] - m["turn"]) <= feed.TOL, "Учет оборота")
            m.update(closed)
        z = s["z"]
        fee = plan["full"]["fee"] - plan["robust"]["fee"]
        price = fsum(
            (w - v) * val
            for w, v, val in zip(s["weights"]["robust"], z, r, strict=True)
            if w != v
        )
        require(
            abs(plan["robust"]["multiplier"] - plan["full"]["multiplier"] - fee - price)
            <= feed.TOL,
            "Цена сделки",
        )
        strict.append((plan, fee, price))
    n = len(strict)
    require((n, late) == (270, 30), "Календарь")
    starts = np.random.default_rng(1729).integers(0, n, (10000, (n + 5) // 6))
    idx = ((starts[:, :, None] + np.arange(6)) % n).reshape(10000, -1)[:, :n]
    applied = {}
    delta = {}
    for k in feed.RULES:
        all_rows = [p[k] for p, _, _ in strict]
        traded = [m for m in all_rows if m["turn"] > 0]
        applied[k] = dict(
            turnover_bp=1e4 * fsum(m["turn"] for m in all_rows) / n,
            bound_bp=1e4 * fsum(m["bound"] for m in all_rows) / n,
            regret_bp=1e4 * fsum(m["regret"] for m in all_rows) / n,
            trades=len(traded),
            no_receipts_deficits=sum(not m["no_receipts"] for m in all_rows),
            passes_with_sales=sum(m["all_sales_stress"] for m in traded),
            passes_cash_alone_no_sales=sum(m["buy_cash_stress"] for m in traded),
            passes_no_sales=sum(m["joint"] for m in traded),
        )
        if k != "robust":
            delta[k] = {
                f + "_bp": interval(
                    [1e4 * (p["robust"][f] - p[k][f]) for p, _, _ in strict], idx
                )
                for f in ("growth", "turnover")
            }
    with (P / "results/sol_2/output/intervals.csv").open() as f:
        source = next(
            r
            for r in csv.DictReader(f)
            if (r["control"], r["metric"], r["block_months"]) == ("full", "growth", "6")
        )
        for k in ["lower", "upper"]:
            require(
                abs(delta["full"]["growth_bp"][k] - float(source[k + "_bps"])) < 1e-8,
                "Основной интервал",
            )
    return dict(
        months=n,
        excluded_late=late,
        shift_bp=SHIFT * 1e4,
        delta_bp=DELTA,
        rule=applied,
        robust_minus=delta,
        saved_fee_bp=1e4 * fsum(x[1] for x in strict) / n,
        price_bp=1e4 * fsum(x[2] for x in strict) / n,
        decision=verdict(delta),
    )


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), indent=2, sort_keys=True, allow_nan=False))
