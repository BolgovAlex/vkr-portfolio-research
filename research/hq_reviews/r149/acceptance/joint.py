"""Сколько дает совместное решение сверх сокращения только покупок"""

from fractions import Fraction as Q
import csv
import json
from math import fsum, log, log1p
from pathlib import Path
import sys
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r149 import feed
from r149.results.astra.api import certificate
from r149.results.sol_1.api import compare
from r149.results.sol_2.api import evaluate
from r149.results.sol_3.api import funding
from r149.results.sol_4.api import tolerance

F = Q(1, 1000)
EPS = Q(1, 10**10)
DELTA = 1e4 * log1p(0.005) / 12
require = feed.require


def record(role, name, **keys):
    path = HERE.parent / "results" / role / "output" / (name + ".csv")
    with path.open(newline="") as stream:
        (r,) = (
            r for r in csv.DictReader(stream) if all(r[k] == v for k, v in keys.items())
        )
    return r


def at_one_percent(s, p):
    """Каждая продажа может недоисполниться на 1% независимо от других"""
    q = (*p["q"], Q(0))
    left = tuple(
        max(Q(0), v - t) / 100 for v, t in zip((*s["c"], s["e"]), q, strict=True)
    )
    stock = p["stock"] + sum(left)
    net = 1 - p["cost"] + F * sum(left)
    low = stock - max(x + y for x, y in zip(q, left, strict=True))
    return (
        5 * stock <= 4 * net
        and net - stock + feed.KEEP * low >= s["due"]
        and net - stock + feed.KEEP * (1 - F) * low >= s["remaining"]
        and all(
            10 * (x + y) <= 1 - p["cost"] + F * y for x, y in zip(q, left, strict=True)
        )
    )


def decision(s):
    require("r" not in s, "Исход передан в решение")
    c = certificate(s)
    require(c["status"] == "OK" and c["same_buys"] and c["saved_sales"], "Механизм")
    d = funding(s)
    require(
        d and d["required_k"] == d["required_j"] and 0 <= d["required_k"] <= 1, "Пороги"
    )
    full = s["plans"][100]["best"]
    for pct in feed.LEVELS:
        plans = s["plans"][pct]
        j, k = plans["best"], plans["simple"]
        z = compare(s, pct)
        require(
            min(j["free"], k["free"], *j["margins"], *k["margins"]) >= 0,
            "Деньги и риски",
        )
        alpha = Q(pct, 100) * (1 - F) / (1 + F)
        saved = k["sells"] - j["sells"]
        require(
            saved >= 0
            and k["buys"] - j["buys"] == alpha * saved
            and z["gap"] == (1 - alpha) * saved
            and k["cost"] - j["cost"] == F * (1 + alpha) * saved,
            "Расходы",
        )
        funded = d["required_j"] <= Q(pct, 100)
        require(
            (j["stock"] == full["stock"]) == funded and (k["q"] == full["q"]) == funded,
            "Полный план",
        )
        if pct == 0:
            main = z
            require(not z["gap"] or z["outside"], "Граница полного плана")
        elif pct == 50:
            require(d["same_half"] == (j["buys"] == k["buys"]), "Половина")
    for arm, key in (("J", "best"), ("K", "simple")):
        limit = tolerance(s, arm)
        require(limit is not None and 0 <= limit["x"] <= 1, "Граница исполнения")
        passed = at_one_percent(s, s["plans"][0][key])
        require((limit["x"] >= Q(1, 100)) == passed, "1% продаж")
        main[arm] = passed
    main["half_changed"] = not d["same_half"]
    return main


def result(row):
    s = {k: v for k, v in row.items() if k != "r"}
    data = decision(s)
    g = evaluate(row)
    require(g and min(g.values()) > 0, "Закрытие")
    data["log"] = log(g["J"]) - log(g["K"])
    data["loss"] = max(0, 1 - g["J"]) - max(0, 1 - g["K"])
    data["prior_log"] = log(g["J"]) - log(g["W"])
    return data


def supported(values, scale):
    require(sum(abs(v) > EPS for v in values) >= 5, "Недостаточная опора")
    return scale * fsum(values) / len(values)


def match(value, target, digits=6):
    require(abs(value - float(target)) <= 0.501 * 10 ** (-digits), "Сводка расчета")
    return round(value, digits)


def book_result(book, all_rows, draws):
    active = [v for ready, v in all_rows if ready]
    require(len(active) == 205 and len(all_rows) == 270, "Календарь")
    control = record("sol_1", "comparison", book=book, pct="0")
    returns = record("sol_2", "comparison", book=book, pair="J-K")
    intervals = record("sol_2", "intervals", book=book, pair="J-K", block="6")
    growth = [v["log"] for _, v in all_rows]
    loss = [v["loss"] for _, v in all_rows]
    prior = [v["prior_log"] for _, v in all_rows]
    ci = np.quantile(
        np.array(growth)[draws].mean(axis=1) * 1e4, [0.025, 0.975], method="linear"
    )
    require(
        int(returns["paired"]) == 270 and int(control["compared"]) == 205, "Число пар"
    )
    kept = sum(v["gap"] > EPS for v in active)
    require(kept == int(control["material_gain"]), "Прибавка")
    passes = {k: sum(v[k] for v in active) for k in ("J", "K")}
    for arm, n in passes.items():
        check = record("sol_4", "tolerance", book=book, window="active", arm=arm)
        require(int(check["ge_1pct"]) == n, "Проверка исполнения")
    return dict(
        active=len(active),
        months=len(growth),
        material=kept,
        prior_material=sum(v["gap"] + v["recovered"] > EPS for v in active),
        on_prior_gain=sum(
            v["gap"] > EPS and v["gap"] + v["recovered"] > EPS for v in active
        ),
        equal_stock_different=sum(v["gap"] == 0 and v["changed"] for v in active),
        half_different_buys=sum(v["half_changed"] for v in active),
        withstand_pct_1=passes,
        stock_gap_pp=match(
            supported([v["gap"] for v in active], 100), control["mean_gap_pp"], 8
        ),
        log_bp=match(supported(growth, 1e4), returns["log_bp"]),
        loss_bp=match(supported(loss, 1e4), returns["downside_bp"]),
        prior_log_bp=match(
            supported(prior, 1e4),
            record("sol_2", "comparison", book=book, pair="J-W")["log_bp"],
        ),
        interval_bp=[
            match(float(x), intervals[k])
            for x, k in zip(ci, ("log_bp_low", "log_bp_high"), strict=True)
        ],
        inside_reference=bool(-DELTA < ci[0] <= ci[1] < DELTA),
    )


def joint(rows):
    results = {b: [] for b in feed.BOOKS}
    for r in rows:
        book = r["book"]
        i = len(results[book])
        require((r["day"], r["end"]) == feed.DAYS[i : i + 2], "Парные месяцы")
        results[book].append((r["ready"], result(r)))
    starts = np.random.default_rng(1729).integers(270, size=(10000, 45))
    draws = ((starts[:, :, None] + np.arange(6)) % 270).reshape(10000, 270)
    return dict(
        books={b: book_result(b, v, draws) for b, v in results.items()},
        s01_reference_bp=round(DELTA, 6),
        path="NOT_RUN",
        annual_var="UNKNOWN",
        actual_execution="UNKNOWN",
    )


if __name__ == "__main__":
    print(
        json.dumps(
            joint(feed.walk(Path(sys.argv[1]), outcomes=True)), indent=2, sort_keys=True
        )
    )
