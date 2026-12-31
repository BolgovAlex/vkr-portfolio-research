"""Основной интервал по долям и отдельная сверка денежных сумм по заявкам"""

import csv
from fractions import Fraction as F
import json
from pathlib import Path
from math import fsum, log1p
import sys
import numpy as np

P = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(P.parent))
from r138 import feed
from r138.results.astra.api import certificate
from r138.results.sol_1.api import structure
from r138.results.sol_2.api import outcome
from r138.results.sol_3.api import cash
from r138.results.sol_4.api import orders

EPS = feed.TOL
LIMIT = 10000 * log1p(0.005) / 12
VARIANTS = ("naive", "safe")


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def classify(lo, avg, hi):
    if -LIMIT < lo <= avg <= hi < LIMIT:
        return "EQUIVALENT"
    if lo > 0 and avg >= LIMIT:
        return "BETTER"
    if hi < 0 and avg <= -LIMIT:
        return "WORSE"
    return "UNKNOWN"


def before(s):
    if s["end"] > feed.STRICT_END:
        return None
    for name, row in s["plans"].items():
        cert = certificate(s, name)
        gap = row["retain"]["F"] - row["simple"]["F"]
        check(
            -EPS <= gap <= cert["refined"] + EPS
            and cert["refined"] <= cert["bound"] + EPS,
            "Граница вложения",
        )
        for method, p in row.items():
            v = structure(s, name, method)
            check(
                v["free"] >= -EPS
                and abs(p["F"] - v["bought"] - v["kept"]) <= EPS
                and abs(p["turn"] - v["turnover"]) <= EPS
                and abs(p["A"] - 1 + v["fee"] + v["shift"]) <= EPS,
                "Состав и деньги",
            )
    return s["plans"]["robust"]


def growth(s, actual, m, name="robust"):
    res = outcome(s, actual, name, m)
    return res["growth"]


def difference(x, y):
    return None if x is None or y is None else x - y


def compare(root):
    values = []
    invested = []
    late = ready = 0
    for s, plan, r in feed.walk(root, before):
        if plan is None:
            late += 1
            continue
        ready += int(s["ready"])
        x, y, z = (growth(s, r, k) for k in feed.METHODS)
        values.append(
            [
                difference(x, y),
                difference(x, z),
                difference(y, z),
                difference(x, growth(s, r, "simple", "history")),
                difference(x, growth(s, r, "simple", "half")),
            ]
        )
        invested.append([plan[k]["F"] for k in feed.METHODS])
    n = len(values)
    check((n, ready, late) == (270, 205, 30), "Календарь")
    gx = np.asarray(values, dtype=float) * 10000
    means = np.mean(gx, axis=0)
    names = [
        ("simple/retain", "robust"),
        ("simple/radial", "robust"),
        ("retain/radial", "robust"),
        ("robust/control", "history"),
        ("robust/control", "half"),
    ]
    path = P / "results/sol_2/output/intervals.csv"
    with path.open() as f:
        published = {
            (r["contrast"], r["target"], int(r["block_months"])): r
            for r in csv.DictReader(f)
        }
    results = {}
    for length in (6, 3, 12):
        start = np.random.default_rng(1729).integers(
            n, size=(10000, (n + length - 1) // length)
        )
        idx = ((start[:, :, None] + np.arange(length)) % n).reshape(10000, -1)[:, :n]
        for j, (contrast, name) in enumerate(names if length == 6 else names[:1]):
            if np.isnan(means[j]):
                results[f"{contrast}:{name}:{length}"] = dict(
                    mean=None, low=None, high=None, decision="UNKNOWN"
                )
                continue
            a, b = np.quantile(
                gx[:, j][idx].mean(axis=1), [0.025, 0.975], method="linear"
            )
            row = published[contrast, name, length]
            check(
                abs(float(row["lower_bps"]) - a) < 1e-6
                and abs(float(row["upper_bps"]) - b) < 1e-6,
                "Парный интервал",
            )
            results[f"{contrast}:{name}:{length}"] = dict(
                mean=round(float(means[j]), 6),
                low=round(float(a), 6),
                high=round(float(b), 6),
                decision=classify(a, means[j], b),
            )
    x, y, z = (fsum(col) / n for col in zip(*invested, strict=True))
    return dict(
        transitions=n,
        ready=ready,
        late=late,
        comparisons_bp=results,
        threshold_bp=round(LIMIT, 6),
        retained_growth_pct=round(float(100 * means[1] / means[2]), 4)
        if np.isfinite(means[1]) and means[2] > 0
        else None,
        retained_investment_pct=round(100 * (x - z) / (y - z), 4) if y > z else None,
        lag_investment_bp=round((y - x) * 10000, 6),
        confirmed_ml=None
        if np.isnan(means[3:]).any()
        else all(
            results[f"robust/control:{key}:6"]["decision"] == "BETTER"
            for key in ("half", "history")
        ),
    )


def reconcile(u, variant):
    b = cash(u, variant)
    q = orders(u, variant)
    if any(
        (w > 0 or c > 0) and p is None
        for c, w, p in zip(u["c"], u["w"], u["prices"], strict=True)
    ):
        check(b is None and q is None, "Пропуск обязательной цены")
        return None
    check(b is not None and q is not None, "Потерянный пакет")
    px = [p or F(0) for p in u["prices"]]
    e = F(str(u["e"])) * feed.V
    kept = [p * t for p, t in zip(px, q["target"], strict=True)]
    deltas = []
    for p, c, left, right, d in zip(
        px, u["c"], q["before"], q["target"], q["delta"], strict=True
    ):
        check(
            left == (F(str(c)) * feed.V // p if p else 0)
            and right >= 0
            and d == right - left,
            "Лоты",
        )
        deltas.append(p * d)
    paid = sum(max(0, d) for d in deltas) * F(1002001, 1000000)
    pending = (e + sum(max(0, -d) for d in deltas)) * F(998001, 1000000)
    opening = feed.V - e - sum(qty * p for qty, p in zip(q["before"], px, strict=True))
    check(
        (opening, paid, pending, sum(kept))
        == (b["opening"], b["paid"], b["pending"], b["stock"])
        and b["free"] == opening - paid
        and b["nav"] == opening - paid + pending + sum(kept),
        "Контроль счета",
    )
    cap = sum(kept) * 5 <= 4 * b["nav"] and max(kept, default=0) * 10 <= b["nav"]
    check(
        cap == q["capped"] and (opening >= paid) == b["funded"] == q["funded"],
        "Лимиты и касса",
    )
    passed = cap and b["funded"]
    check(variant != "safe" or passed, "Нарушена гарантия safe")
    return passed, q["target"], any(q["delta"])


def amounts(root):
    result = {
        k: dict(
            frames=0,
            ready=0,
            observed=0,
            unknown=0,
            changed=0,
            naive=0,
            safe=0,
            safe_orders=0,
        )
        for k in ("strict", "late")
    }
    for u in feed.nominal(root):
        r = result["strict" if u["end"] <= feed.STRICT_END else "late"]
        r["frames"] += 1
        r["ready"] += int(u["ready"])
        naive, safe = (reconcile(u, v) for v in VARIANTS)
        if safe is None:
            r["unknown"] += 1
            continue
        r["observed"] += 1
        r["changed"] += int(naive[1] != safe[1])
        r["naive"] += int(naive[0])
        r["safe"] += int(safe[0])
        r["safe_orders"] += int(safe[2] and u["ready"])
    check([r["frames"] for r in result.values()] == [107, 30], "Окна с ценой")
    for row in result.values():
        if not row["safe_orders"]:
            row["conclusion"] = "UNKNOWN"
    return result


def joint(root):
    sections = {}
    for name, evaluate in (("fractions", compare), ("lots", amounts)):
        try:
            sections[name] = evaluate(root)
        except (
            ValueError,
            KeyError,
            TypeError,
            ArithmeticError,
            OSError,
            StopIteration,
        ) as error:
            sections[name] = dict(status="STOP", error=type(error).__name__)
    return sections


if __name__ == "__main__":
    root = Path(sys.argv[1])
    report = joint(root)
    print(
        json.dumps(
            report,
            allow_nan=False,
            sort_keys=True,
            indent=2,
        )
    )
    if any(v.get("status") == "STOP" for v in report.values()):
        sys.exit(1)
