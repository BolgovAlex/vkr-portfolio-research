"""Допуск и цена потери одной позиции на тех же трех счетах"""

from collections import Counter
import csv
from fractions import Fraction as Q
import json
from math import fsum, log
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r146 import feed
from r146.results.astra.api import certificate
from r146.results.sol_1.api import compare
from r146.results.sol_2.api import evaluate
from r146.results.sol_3.api import funding
from r146.results.sol_4.api import reprice

require = feed.require
OUT = HERE.parent / "results"
FEE = Q(1, 1000)


def signal(row):
    return {k: v for k, v in row.items() if k != "r"}


def check_limits(s, plan, z=FEE):
    left = feed.slacks(s, plan, 1, feed.SHOCK, z)
    require(min(left) >= 0 and plan["cash"] >= 0, "Два срока и лимиты")
    return left


def decision(s):
    history = s["history"]
    due = Q(3, 4) * history[0] / history[-1] if len(history) == 12 else 0
    rest = Q(3, 4) * max(history[-11:]) / history[-1]
    require(due == s["due"] and rest == s["remaining"], "Старты")
    cert = certificate(s)
    level = compare(s, 1)
    guard = s["guard"]
    require(
        cert["status"] == level["status"] == s["status"] and guard and s["wipe"],
        "Общая база",
    )
    require(
        level["scale"] == guard["scale"]
        and s["wipe"]["stock"] <= level["stock"] == guard["stock"] <= s["cap"]["stock"],
        "Порядок вложений",
    )
    slacks = check_limits(s, guard)
    require(slacks[:2] == (cert["due_slack"], cert["remaining_slack"]), "Срок продажи")
    if s["status"] == "CUT":
        require(min(slacks[:2]) == 0, "Касание годовой границы")
    require(
        (level["edge"] is not None and level["edge"] >= feed.SHOCK)
        == (s["status"] == "FULL"),
        "Предельное падение",
    )
    return cert


def cash_limit(s, pct):
    test = funding(s, pct, True)
    free = 1 - sum(s["c"], s["e"])

    def margin(plan):
        return free + Q(pct, 100) * (1 - FEE) * plan["sells"] - (1 + FEE) * plan["buys"]

    p = s["guard"]
    require(test["margin"] == margin(p), "Покупательная способность")
    q = feed.point(s, test["scale"], 10, 0)
    check_limits(s, q)
    reduced = test["scale"] < p["scale"]
    require(
        test["scale"] <= p["scale"]
        and (test["status"] == "REDUCE") == reduced == (margin(p) < 0),
        "Задержка выручки",
    )
    require(margin(q) >= 0 and (not reduced or margin(q) == 0), "Размер покупки")
    return test["scale"]


def price(s):
    r = reprice(s, 100)
    z = feed.sale_cost(10, 100)
    fixed = feed.point(s, s["guard"]["scale"], 10, 100)
    require(
        min(feed.slacks(s, fixed, 1, feed.SHOCK, z)) == r["fixed_min"],
        "Расходы на обоих этапах",
    )
    q = feed.point(s, r["scale"], 10, 100)
    check_limits(s, q, z)
    require(
        (q["scale"] < fixed["scale"]) == (r["fixed_min"] < 0)
        and q["stock"] == r["stock"],
        "Пересчет",
    )
    return r["fixed_min"] < 0


def mean(values, unit, expected):
    require(sum(abs(v) > feed.EPS for v in values) >= 5, "Недостаточная опора")
    m = round(unit * fsum(values) / len(values), 6)
    require(float(expected) == m, "Сверка опубликованной оценки")
    return m


def summary(book, returns, stocks):
    with (OUT / "sol_1/output/amounts.csv").open(newline="") as f:
        ref = {
            r["metric"]: r["mean"]
            for r in csv.DictReader(f)
            if r["sample"] == "active" and r["book"] == book
        }
    with (OUT / "sol_2/output/comparisons.csv").open(newline="") as f:
        by = {
            r["control"]: r["log_change_bp"]
            for r in csv.DictReader(f)
            if r["scope"] == "ALL" and r["book"] == book and r["status"] == "OK"
        }
    return dict(
        active_stock_pct=mean(stocks, 100, ref["stock_1"]),
        **{"log_vs_" + k + "_bp": mean(v, 10000, by[k]) for k, v in returns.items()},
    )


def joint(rows):
    scope = feed.scope(rows)
    require(
        len(rows) == 810
        and feed.DAYS[0] == "1996-12-31"
        and feed.DAYS[-1] == "2019-06-28",
        "Граница данных",
    )
    for role in ("astra", "sol_1", "sol_2", "sol_3", "sol_4"):
        report = json.loads((OUT / role / "output/summary.json").read_text())
        require(report["scope"] == scope, role)
    early = Counter()
    books = {}
    for book in feed.BOOKS:
        chosen = [row for row in rows if row["book"] == book]
        require(tuple(row["day"] for row in chosen) == feed.DAYS[:-1], "Даты")
        counts = Counter()
        returns = {"cap": [], "wipe": []}
        stocks = []
        for i, row in enumerate(chosen):
            s = signal(row)
            require(
                len(s["history"]) == min(12, i + 1) and s["end"] == feed.DAYS[i + 1],
                "Календарь",
            )
            cert = decision(s)
            guard = s["guard"]
            if cert["early_reject"]:
                early[s["day"]] += 1
            counts["early_reject"] += cert["early_reject"]
            counts["fail_100bp"] += price(s)
            zero = cash_limit(s, 0)
            half = cash_limit(s, 50)
            require(zero <= half, "Допуск по деньгам")
            counts["cut_without_receipts"] += zero < guard["scale"]
            counts["cut_half_receipts"] += half < guard["scale"]
            if s["ready"]:
                counts["full_active"] += s["status"] == "FULL"
                counts["fail_at_zero"] += s["edge"] is None
                stocks.append(guard["stock"])
            else:
                require(
                    guard["stock"] == 0 and s["status"] == "FULL", "Месяц в деньгах"
                )
            observed = evaluate(row)
            g = feed.growth(guard, row)
            require(
                observed["status"] == s["status"]
                and abs(g - observed["factor"]) < 1e-12,
                "Оценка",
            )
            for base, series in returns.items():
                gap = log(g) - log(feed.growth(s[base], row))
                require(abs(gap - observed["log_" + base]) < 1e-12, "Парная разность")
                series.append(gap)
            counts["outside"] += observed["outside"]
            counts["shortfall"] += observed["shortfall"] > feed.EPS
        require(len(stocks) == 205, "Охват")
        books[book] = dict(
            active=len(stocks), **counts, **summary(book, returns, stocks)
        )
    return dict(
        scope=scope,
        books=books,
        early_months=len(early),
        actual_execution="UNKNOWN",
        annual_var="UNKNOWN",
        path="NOT_RUN",
    )


if __name__ == "__main__":
    print(
        json.dumps(joint(tuple(feed.walk(Path(sys.argv[1])))), indent=2, sort_keys=True)
    )
