"""Сопоставление прогноза, решения и возможности оплатить покупки"""

from collections import Counter
import csv
import json
from math import fsum, isclose, log, log1p
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r152 import feed
from r152.results.astra.api import forecast
from r152.results.sol_1.api import split
from r152.results.sol_2.api import growth
from r152.results.sol_3.api import funding
from r152.results.sol_4.api import friction


def check(a, b):
    feed.require(
        isclose(a, b, abs_tol=1e-12, rel_tol=1e-10), "Несогласованные результаты"
    )


def public_score(result):
    return {key: result[key] for key in ("n", "mean", "low", "high")}


def can_pay(row, key):
    p = row["points"][key]
    return (
        1 - fsum((*row["c"], row["e"])) - (1 + feed.FEE_BP / 10000) * p["buys"]
        >= -feed.EPS
    )


def action_counts(rows):
    counts = Counter()
    for r in rows:
        h, b = (r["choice"][k] for k in feed.LAWS)
        both = can_pay(r, h) and can_pay(r, b)
        counts["both"] += both
        if not r["ready"]:
            feed.require(h == b and both, "Обязательный выход")
            continue
        counts["active_both"] += both
        counts["H_" + h + "_B_" + b] += 1
        if h != b:
            counts["switches"] += 1
            counts["switches_both"] += both

            def realised(key):
                return log(r["points"][key]["A"]) + log1p(r["y"][key])

            counts["wins_after_cost"] += realised(b) > realised(h) + feed.EPS
    return counts


def joint(rows):
    feed.require(len(rows) == 270 and sum(r["ready"] for r in rows) == 205, "Окно")
    s = forecast(rows)
    parts = split(rows)
    feed.require(parts is not None and s["n"] == 205, "Прогноз")
    check(s["mean"], fsum(parts.values()))
    cash = funding(rows)
    g = growth(rows)
    stress = friction(rows, feed.FEE_BP, 0)
    counts = action_counts(rows)
    check(g["mean"], g["cost"] + g["exposure"])
    check(g["mean"], stress["mean"])
    check(g["mean"], stress["fixed"])
    feed.require(
        counts["switches"] == g["switches"] == stress["switches"], "Число переключений"
    )
    feed.require(counts["both"] == cash["common"], "Деньги")
    source = HERE.parent / "results"
    with (source / "sol_1/output/comparison.csv").open(newline="") as src:
        e = next(row for row in csv.DictReader(src) if row["basket"] == "E")
    for k in ("mean", "low", "high"):
        check(s[k], float(e[k + "_score"]))
    with (source / "sol_2/output/comparison.csv").open(newline="") as src:
        control = next(row for row in csv.DictReader(src) if row["key"] == "H")
    feed.require(
        int(control["net_wins"]) == counts["wins_after_cost"],
        "Победы при смене решения",
    )
    feed.require(
        counts["switches"] < 5 and control["mean_log_bp"] == "UNKNOWN",
        "Граница публикации",
    )
    with (source / "sol_3/output/paired.csv").open(newline="") as src:
        zero = next(row for row in csv.DictReader(src) if row["available_pct"] == "0")
    for k in ("both", "active_both", "switches_both"):
        check(counts[k], int(zero[k]))
    return dict(
        months=len(rows),
        score=public_score(s),
        parts=parts,
        actions=counts,
        requires_sales=cash,
        effect_B_minus_H="SUPPRESSED",
        annual_var="UNKNOWN",
        actual_execution="UNKNOWN",
        independent_return="UNKNOWN",
    )


if __name__ == "__main__":
    print(
        json.dumps(joint(tuple(feed.walk(Path(sys.argv[1])))), sort_keys=True, indent=2)
    )
