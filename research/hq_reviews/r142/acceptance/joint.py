"""Вклад месячных решений в разность ES по собственным худшим окнам"""

import json
from itertools import combinations
from math import fsum, prod
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r142 import feed
from r142.results.astra.api import bridge
from r142.results.sol_1.api import components, decompose
from r142.results.sol_1.publication import support, MIN_SUPPORT
from r142.results.sol_2.api import dependence
from r142.results.sol_3.api import charges, _refund
from r142.results.sol_4.api import selection


def same(a, b):
    feed.require(abs(a - b) <= feed.CHECK, "Вклады не согласованы")


def check_refund(case, side, bound):
    weights = case["w" + side]
    gains = []
    for i, w in enumerate(weights):
        if not w:
            continue
        rows = case["months"][i : i + feed.YEAR]
        upper = prod(r["g" + side] + r["f" + side] for r in rows)
        actual = prod(r["g" + side] for r in rows)
        gains.append(w * (upper - actual))
    same(bound, fsum(gains))


def protect(columns):
    for row in columns:
        feed.require(support(row) >= MIN_SUPPORT, "Недостаточно вкладов")
    for a, b in combinations(columns, 2):
        for sign in (-1, 1):
            n = support([x + sign * y for x, y in zip(a, b, strict=True)])
            feed.require(n == 0 or n >= MIN_SUPPORT, "Выделяется малая сумма")


def sources(case):
    parts, _, _ = decompose(case)
    refund = _refund(case)
    months = [parts["equal", "exposure"], parts["equal", "selection"], parts["fees"]]
    months += [[fsum(v) for v in zip(*months, strict=True)], refund.months]
    gap = [(x - y) * w for x, y, w in zip(case["x"], case["y"], case["w"], strict=True)]
    return months, [gap, refund.windows]


def summary(case, known, published=None):
    link = bridge(case)
    shares = components(case)
    history = dependence(case)
    fees = charges(case)
    split = selection(case)
    gap = link["gap"]
    feed.require(abs(100 * gap - known["own_pp"]) <= 0.00000051, "Граница R141")
    same(gap, link["linked"])
    same(gap, fsum(shares[k] for k in ("exposure", "selection", "fees")))
    same(shares["selection"], fsum(split[k] for k in ("only_x", "only_y", "common")))
    same(shares["selection"], split["more_x"] + split["more_y"])
    same(shares["fees"], fees["difference"])
    same(fees["difference"], fees["candidate"] - fees["control"])
    check_refund(case, "x" if gap >= 0 else "y", fees["refund_bound"])
    n = len(case["x"])
    feed.require(
        sum(history[k] for k in ("negative", "zero", "positive")) == n, "Удаление"
    )
    feed.require(
        history["disjoint"] * feed.YEAR <= history["covered"] <= len(case["months"]),
        "Пересечение",
    )
    active = sum(w > 0 for w in case["w"])
    # Считаем вклады, а не количество положительных весов
    for i, series in enumerate(sources(case)):
        if published is not None:
            published[i].extend(series)
            series = published[i]
        protect(series)
    return dict(
        gap_pp=round(100 * gap, 6),
        parts_pp={
            k: round(100 * shares[k], 6) for k in ("exposure", "selection", "fees")
        },
        selection_leads_all=shares["stable"],
        refund_bound_pp=round(100 * fees["refund_bound"], 4),
        refund_insufficient=fees["refund_bound"] < abs(gap),
        tail_windows=active,
        interior_only=link["interior"],
        deletion_flips=history["negative"]
        if gap > 0
        else history["positive"]
        if gap < 0
        else 0,
        history=history,
    )


def joint(root):
    p = feed.panel(root)
    previous = json.loads(
        (HERE.parents[1] / "r141/acceptance/output/joint.json").read_text()
    )
    feed.require(p["scope"] == previous["scope"], "Разный горизонт")
    published = ([], [])
    return dict(
        scope=p["scope"],
        pairs={
            key: summary(case, previous["pairs"][key], published)
            for key, case in p["cases"].items()
        },
        causal_effect="UNKNOWN",
        independent_window="UNKNOWN",
    )


if __name__ == "__main__":
    print(json.dumps(joint(Path(sys.argv[1])), sort_keys=True, indent=2))
