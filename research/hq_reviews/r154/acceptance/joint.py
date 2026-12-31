"""Сверка очередности, номиналов и реализованного эффекта"""

import json
from math import fsum, isclose
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r154 import feed
from r154.results.astra.api import forecast
from r154.results.sol_1.api import bounds
from r154.results.sol_2.api import growth
from r154.results.sol_3.api import funding
from r154.results.sol_4.api import friction


def published(role):
    return json.loads(
        (HERE.parent / "results" / role / "output" / "summary.json").read_text()
    )


def check(x, y):
    feed.require(isclose(x, y, abs_tol=1e-12, rel_tol=1e-10), "Не совпали результаты")


def terms(r):
    A = r["A"]
    feed.require(
        r["rho_pct"] == r["slip_bp"] == 0
        and (1 + r["a"]) * r["budget"] <= r["cash"] + feed.EPS,
        "Оплата",
    )
    check(A, 1 - feed.FEE_BP / 10000 * (r["sales"] + r["budget"]))
    for k in feed.RULES:
        x = r["x"][k]
        paid = fsum(max(0, v - c) for v, c in zip(x, r["c"], strict=True))
        sold = r["e"] + fsum(max(0, c - v) for v, c in zip(x, r["c"], strict=True))
        check(paid, r["budget"])
        check(sold, r["sales"])
        check(fsum(x), fsum(r["x"]["U"]))
        feed.require(
            fsum(x) <= 0.8 * A + feed.EPS
            and max(x, default=0) <= 0.1 * A + feed.EPS
            and min(x, default=0) >= 0,
            "Доли",
        )


def benefit(g):
    return all(g[k]["mean"] >= feed.DELTA and g[k]["low"] > 0 for k in ("B_H", "B_U"))


def links(g, o):
    check(g["B_H"]["mean"], o["gap_H"] - o["gap_B"])
    check(g["B_H"]["mean"], g["B_U"]["mean"] - g["H_U"]["mean"])
    for k in feed.LAWS:
        check(o["mean"] - g[k + "_U"]["mean"], o["gap_" + k])


def joint(rows):
    n = len(rows)
    active = sum(r["ready"] for r in rows)
    feed.require((n, active) == (270, 205), "Окно")
    for r in rows:
        terms(r)
    f = forecast(rows)
    o = bounds(rows)
    g = growth(rows)
    c = funding(rows)
    trade = friction(rows)
    links(g, o)
    for k in feed.LAWS:
        check(f[k]["linear"] - f[k]["penalty"], f[k]["exact"])
        feed.require(f[k]["penalty"] >= -feed.EPS, "Кривизна")
    check(trade["mean"], g["B_H"]["mean"])
    check(trade["equity"], active / n * c["equity"])
    feed.require(
        trade["changed"] == g["B_H"]["changed"] == c["changed"] <= c["choice"]
        and c["limited"] + c["full"] == active,
        "Состав покупок",
    )
    pub = published("sol_2")["comparisons"]
    for key, v in g.items():
        p = pub[key]
        feed.require(
            p["changed"] == v["changed"] == p["up"] + p["down"] + p["tie"], "Знаки"
        )
        for field in ("mean", "low", "high"):
            target = p["mean_log_bp"] if field == "mean" else p["intervals"]["6"][field]
            feed.require(abs(v[field] * 1e4 - target) <= 0.00000051, "Границы")
    check(o["mean"], published("sol_1")["estimates"]["upper_u"]["mean_bp"] / 1e4)
    feed.require(
        c["choice"] == published("sol_3")["levels"][0]["choice"],
        "Число свободных решений",
    )
    return dict(
        months=n,
        active=active,
        own_forecast=f,
        hindsight=o,
        net=g,
        availability=c,
        benefit_B=benefit(g),
        execution="UNKNOWN",
        annual_var="UNKNOWN",
        independent_return="UNKNOWN",
    )


if __name__ == "__main__":
    print(
        json.dumps(
            joint(tuple(feed.walk(Path(sys.argv[1]), with_close=True))),
            allow_nan=False,
            sort_keys=True,
            indent=2,
        )
    )
