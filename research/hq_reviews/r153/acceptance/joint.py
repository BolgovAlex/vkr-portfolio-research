"""Сверка численного минимума, потери прироста и условий оплаты"""

import json
from math import fsum, isclose
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r153 import feed
from r153.results.astra.api import forecast
from r153.results.sol_1.api import realized
from r153.results.sol_2.api import growth
from r153.results.sol_3.api import funding
from r153.results.sol_4.api import friction


def check(a, b):
    feed.require(isclose(a, b, abs_tol=1e-12, rel_tol=1e-10), "Не совпали результаты")


def published(role):
    return json.loads(
        (HERE.parent / "results" / role / "output" / "summary.json").read_text()
    )


def verdict(result, g):
    return dict(
        loss_decrease=result["high"] < 0,
        growth_floor=g["low"] > -feed.DELTA,
        growth_gain=g["mean"] >= feed.DELTA and g["low"] > 0,
        both=result["high"] < 0 and g["low"] > -feed.DELTA,
    )


def relation(l, g, base, total):
    check(g["correction"], -l["mean"] * l["n"] / total)
    check(g["mean"], fsum(g[k] for k in ("simple", "correction", "cost")))
    check(g["mean"], base["mean"])
    check(g["cost"], base["cost"])


def joint(rows):
    active = [r for r in rows if r["ready"]]
    feed.require(len(rows) == 270 and len(active) == 205, "Окно")
    for r in active:
        feed.require(-1e-12 <= r["gap"] <= feed.TOL, "Разрыв")
        for w in r["w"].values():
            check(fsum(w), feed.TOTAL)
            feed.require(0 <= min(w) <= max(w) <= feed.CAP, "Доля выпуска")
    f = forecast(rows)
    l = realized(rows)
    g = growth(rows)
    cash = funding(rows)
    base = friction(rows, feed.FEE_BP, 0)
    feed.require(l["n"] == len(active) and f["var_H"] <= feed.TOL, "Дисперсия H")
    relation(l, g, base, len(rows))
    both = sum(
        all(
            (1 + feed.FEE_BP / 10000) * r["points"][k]["buys"]
            <= 1 - fsum((*r["c"], r["e"])) + feed.EPS
            for k in feed.SIZES
        )
        for r in active
    )
    feed.require(
        cash["0"]["active_both"] == both
        and cash["0"]["both"] == both + 65
        and cash["100"]["both"] == 270,
        "Доступность выручки",
    )
    feed.require(cash == published("sol_3")["funding"], "Оплата")
    obs = published("sol_1")["contrast"]
    for field, name, scale, prefix in (
        ("mean", "L_bp", 1e4, ""),
        ("variance", "variance_bp2", 1e8, "var_"),
    ):
        check(l[field], obs[name]["mean"] / scale)
        for side in ("low", "high"):
            check(l[prefix + side], obs[name]["intervals"]["6"][side] / scale)
    scores = next(x for x in published("astra")["intervals"] if x["block"] == 6)
    check(f["mse"], scores["b_minus_h_bp2"] / 1e8)
    report = published("sol_2")["growth"]
    for value, target in (
        (g["mean"], report["V_minus_E"]),
        (g["low"], report["intervals"]["6"]["low"]),
        (g["high"], report["intervals"]["6"]["high"]),
    ):
        feed.require(abs(value * 1e4 - target) <= 0.00000051, "Опубликованный рост")
    return dict(
        months=len(rows),
        active=len(active),
        contrast="V-E",
        forecast=f,
        realized=l,
        growth=g,
        available=cash,
        evidence=verdict(l, g),
        annual_var="UNKNOWN",
        actual_execution="UNKNOWN",
        independent_return="UNKNOWN",
    )


if __name__ == "__main__":
    print(
        json.dumps(
            joint(tuple(feed.walk(Path(sys.argv[1])))),
            allow_nan=False,
            sort_keys=True,
            indent=2,
        )
    )
