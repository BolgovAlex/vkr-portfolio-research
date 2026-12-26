"""Сверка 480 значений с R22 и проверка границ после расходов"""
from fractions import Fraction as Q
import json
from pathlib import Path
import subprocess
import sys

from . import fee
from .inputs import require


def compare(call, verification, estimates, checks, scenarios):
    worker = Path(__file__).with_name("reference.py")
    raw = subprocess.check_output([sys.executable, "-I", "-S", "-B", str(worker)], cwd=verification)
    ref = json.loads(raw)
    require((ref["model"], ref["signal"]) == (call.job["model"], call.job["signal"]), "R22 key")
    require(len(estimates) == len(checks) == 4 and len(scenarios) == 240, "scenario count")
    for row, limits in zip(estimates, checks, strict=True):
        name = row["interpolation"]+"/"+row["current"]
        case = ref["cases"][name]
        values = [Q(x) for x in case["gross"]]
        actual = [r for r in scenarios if r["interpolation"]+"/"+r["current"] == name]
        require([v["scenario"] for v in actual] == list(range(1,61)), "scenario order")
        for r,v in zip(actual, values, strict=True):
            require(r["multiplier"] == fee.number(v) and r["before_fee"] == fee.number(v+Q(case["fee"]))
                    and r["below_one"] == (v < 1), "R22 portfolio multiplier")
        require(row["minimum"] == fee.number(min(values)) and row["maximum"] == fee.number(max(values))
                and row["mean"] == fee.number(sum(values)/len(values))
                and row["fee"] == fee.number(Q(case["fee"])) and row["below_one"] == sum(x < 1 for x in values)
                and row["feasible"] == limits["feasible"] == case["valid"], "R22 summary")


def boundaries():
    def example(weight, n, exits):
        return fee.evaluate(list(map(str,range(n))), [weight]*n, exits, [[Q(0)]*n]*60)[:2]

    stats, limits = example(Q(1,10), 8, Q(0))
    require(limits["feasible"] and stats["fee_pct_of_spread"] == "UNKNOWN"
            and stats["below_one"] == 0, "inclusive caps or flat scenario")
    stats, limits = example(Q(1,10), 8, Q(1,10))
    require(not limits["feasible"] and limits["issues_over_limit"] == 8
            and Q(limits["stock_margin"]) < 0 and stats["below_one"] == 60
            and stats["below_one_before_fee"] == 0, "post-fee violation")
    _, limits = example(Q(9,100), 9, Q(0))
    require(not limits["feasible"] and not limits["issues_over_limit"], "aggregate cap")
    _, limits = example(Q(11,100), 1, Q(0))
    require(not limits["feasible"] and Q(limits["stock_margin"]) > 0, "single cap")
    _, limits = example(Q(-1,100), 1, Q(0))
    require(not limits["feasible"], "negative weight")
