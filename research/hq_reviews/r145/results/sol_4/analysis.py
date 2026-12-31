"""Проверка точного запаса смещения и счетчики разовых планов"""

from fractions import Fraction

from r145 import feed
from r145.results.sol_4.api import LIMITS, _plans, _slacks

GRID = (0, 1, 5, 10, 25, 50, 100)
SCENARIOS = ((3, 0), *((10, bp) for bp in GRID))
FEE10 = Fraction(10, 10_000)


def slippage_cap(row, plan):
    """Предел фиксированного плана при комиссии 10 б.п. и исходной цене"""
    if plan is None:
        return {"status": "STOP", "cap": None, "binding": ()}
    limits = _slacks(row, plan)
    if min(limits.values()) < 0:
        raise ValueError("BASE10_INFEASIBLE")
    loading = (1 + FEE10) * plan["buys"] + (1 - FEE10) * plan["sells"]
    if not loading:
        return {"status": "NO_TURNOVER", "cap": None, "binding": ()}
    slopes = {"cash": loading, "name": loading / 10, "stock": 4 * loading / 5}
    bounds = {k: limits[k] / slopes[k] for k in LIMITS}
    cap = min(bounds.values())
    return {"status": "BOUNDED", "cap": cap, "binding": tuple(k for k in LIMITS if bounds[k] == cap)}


def cap_passes(bound, bp):
    if bound["status"] == "STOP":
        return False
    return bound["cap"] is None or Fraction(bp, 10_000) <= bound["cap"]


def _check_revised(row, revised):
    plan = revised["plan"]
    if plan is None:
        if revised["status"] != "STOP":
            raise ValueError("PROTECTION_STATUS")
        return
    if min(_slacks(row, plan).values()) < 0:
        raise ValueError("PROTECTION_LIMIT")
    expected = "FULL" if plan["scale"] == 1 else "CUT"
    if revised["status"] != expected:
        raise ValueError("PROTECTION_STATUS")


def examine(row):
    """Сигнальные поля, точные планы и проверка фиксированного лимита"""
    original = row["guard"]["plan"]
    scenarios = {rate: _plans(row, *rate) for rate in SCENARIOS}
    if scenarios[3, 0][0] != row["guard"]:
        raise ValueError("BASELINE_CHECK")
    ten = scenarios[10, 0][0]["plan"]
    bound = slippage_cap(row, ten)
    for (fee, bp), (revised, _) in scenarios.items():
        _check_revised(row, revised)
        new = revised["plan"]
        if new is not None and (original is None or new["scale"] > original["scale"]):
            raise ValueError("COST_MONOTONICITY")
        if fee == 10 and ten is not None:
            checked = feed.point(row, ten["scale"], fee_bp=10, slip_bp=bp)
            if (min(_slacks(row, checked).values()) >= 0) != cap_passes(bound, bp):
                raise ValueError("CAP_CHECK")
    return {"source": row, "scenarios": scenarios, "bound": bound}


def by_schedule(cases, book, fee, bp):
    states = [case["scenarios"][fee, bp] for case in cases]
    statuses, fixed = [], []
    frozen10 = None if fee == 3 else 0
    new_stop = exit_only = plan_reduced = paired = 0
    for case, (new, slacks) in zip(cases, states, strict=True):
        base = case["source"]["guard"]["plan"]
        plan = new["plan"]
        statuses.append(new["status"])
        if slacks is not None:
            fixed.append(slacks)
        if base is not None and plan is None:
            new_stop += 1
        if plan is not None and plan["scale"] == 0:
            exit_only += 1
        if base is not None and plan is not None:
            paired += 1
            plan_reduced += plan["stock"] < base["stock"]
        if frozen10 is not None:
            frozen10 += cap_passes(case["bound"], bp)
    fails = [s for s in fixed if min(s.values()) < 0]
    return {
        "book": book, "fee_bp": fee, "slip_bp": bp, "price_percent": bp / 100,
        "months": len(cases), "full": statuses.count("FULL"), "cut": statuses.count("CUT"),
        "stop": statuses.count("STOP"), "exit_only": exit_only, "new_stop": new_stop,
        "fixed_tested": len(fixed), "fixed_pass": len(fixed) - len(fails), "fixed_fail": len(fails),
        **{f"fixed_{k}_fail": sum(s[k] < 0 for s in fails) for k in LIMITS},
        "paired": paired, "reduced": plan_reduced, "fixed10_pass": frozen10,
    }


def headroom(cases, book):
    bounds = [case["bound"] for case in cases]
    return {
        "book": book, "months": len(cases), "stop10": sum(b["status"] == "STOP" for b in bounds),
        "no_turnover": sum(b["status"] == "NO_TURNOVER" for b in bounds),
        "zero": sum(b["cap"] == 0 for b in bounds),
        "positive": sum(b["cap"] is not None and b["cap"] > 0 for b in bounds),
        **{f"{k}_binds": sum(k in b["binding"] for b in bounds) for k in LIMITS},
        "pass_1bp": sum(cap_passes(b, 1) for b in bounds),
        "pass_100bp": sum(cap_passes(b, 100) for b in bounds),
    }
