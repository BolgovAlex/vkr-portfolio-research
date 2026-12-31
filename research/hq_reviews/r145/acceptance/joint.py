"""Сопоставление пяти результатов на каждой паре счета и сигнала"""

from collections import Counter
import csv
from fractions import Fraction as Q
import json
from math import fsum, log
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r145 import feed
from r145.results.astra.api import certificate
from r145.results.sol_1.api import compare
from r145.results.sol_2.api import evaluate
from r145.results.sol_3.api import funding
from r145.results.sol_4.api import stress

require = feed.require
OUT = HERE.parent / "results"


def signal(row):
    return {k: v for k, v in row.items() if k not in ("r", "g")}


def check_plan(s, scale):
    p = feed.point(s, scale)
    require(min(p["cash"] - s["D"], p["stock_slack"], p["name_slack"]) >= 0, "Защита")
    return p


def check_funding(s, plan):
    free = 1 - sum(s["c"], s["e"])
    cost = Q(10003, 10000)
    margin = free - cost * plan["buys"]
    zero = funding(s, 0, True)
    half = funding(s, 50, True)
    require(
        zero["margin"] == margin
        and 0 <= zero["scale"] <= half["scale"] <= plan["scale"],
        "Порядок допуска",
    )
    if margin < 0:
        q = check_plan(s, zero["scale"])
        require(
            zero["status"] == "REDUCE" and cost * q["buys"] == free,
            "Дополнительное сокращение",
        )
    else:
        require(zero["scale"] == plan["scale"], "Лишнее сокращение")
    return (
        free < cost * s["raw"]["buys"],
        zero["status"] == "REDUCE",
        half["status"] == "REDUCE",
    )


def public_mean(book, series):
    require(sum(abs(v) > feed.EPS for v in series) >= 5, "Недостаточная опора")
    with (OUT / "sol_2/output/comparison.csv").open(newline="") as stream:
        r = next(
            t
            for t in csv.DictReader(stream)
            if t["scope"] == "ALL" and t["book"] == book
        )
    result = round(fsum(series) * 10000 / len(series), 6)
    require(
        r["status"] == "OK"
        and int(r["measured"]) == len(series)
        and float(r["log_change_bp"]) == result,
        "Разность логарифмов",
    )
    return result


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
    unsafe = Counter()
    books = {}
    for book in feed.BOOKS:
        chosen = [row for row in rows if row["book"] == book]
        require(tuple(row["day"] for row in chosen) == feed.DAYS[:-1], "Даты")
        counts = Counter()
        changes = []
        for i, row in enumerate(chosen):
            s = signal(row)
            result = certificate(s)
            price = compare(s)
            require(
                result["status"] == s["guard"]["status"]
                and len(s["history"]) == min(12, i + 1),
                "История",
            )
            flat = s["flat"]["plan"]
            if flat is not None:
                failed = flat["cash"] < result["reserve"]
                require(failed == price["unsafe"], "Статичный резерв")
                if failed:
                    unsafe[s["day"]] += 1
                    counts["flat_unsafe"] += 1
            counts["active"] += s["ready"]
            if result["status"] == "STOP":
                require(evaluate(row)["factor"] is None, "Отказ")
                continue
            plan = s["guard"]["plan"]
            require(
                plan == check_plan(s, plan["scale"])
                and plan["stock"] <= price["upper"],
                "Граница вложений",
            )
            counts["cut_active"] += bool(s["ready"] and result["status"] == "CUT")
            raw_fail, extra, half = check_funding(s, plan)
            counts["raw_cash_fail"] += raw_fail
            counts["funding_cut"] += extra
            counts["funding_cut_half"] += half
            require(not extra or raw_fail, "Возник новый дефицит")
            at_ten = stress(s, 10, 0)
            require(at_ten["scale"] is not None, "Недопуск при 10 б.п.")
            tightened = feed.point(s, at_ten["scale"], 10, 1)
            counts["fail_one_bp"] += (
                min(
                    tightened["cash"] - s["D"],
                    tightened["name_slack"],
                    tightened["stock_slack"],
                )
                < 0
            )
            actual = evaluate(row)
            growth = feed.growth(plan, row)
            require(
                abs(float(actual["factor"]) - growth) < feed.EPS
                and abs(log(growth / row["g"]) - actual["log_change"]) < feed.EPS,
                "Следующая оценка",
            )
            changes.append(actual["log_change"])
        books[book] = dict(
            **counts,
            admitted=len(changes),
            mean_log_change_bp=public_mean(book, changes),
        )
    return dict(
        scope=scope,
        books=books,
        unsafe_months=len(unsafe),
        unsafe_on_all_three=sum(n == 3 for n in unsafe.values()),
        actual_execution="UNKNOWN",
        annual_var="UNKNOWN",
        path="NOT_RUN",
    )


if __name__ == "__main__":
    print(
        json.dumps(joint(tuple(feed.walk(Path(sys.argv[1])))), indent=2, sort_keys=True)
    )
