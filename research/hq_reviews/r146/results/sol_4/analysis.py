"""Точные потери запасов и счетчики допуска без чтения исхода"""

from collections import Counter
from fractions import Fraction

from r146 import feed
from r146.results.sol_4.api import FEE_BP, GRID, K, LIMITS, _trial

FEE = Fraction(FEE_BP, 10_000)


def fixed_loss(row, slip_bp, fixed, slacks):
    """Разделить сдвиг запасов на исполнение сейчас и следующий выход"""
    base = row["guard"]
    if base is None:
        return None
    s = Fraction(slip_bp, 10_000)
    residual = (1 - feed.SHOCK) * feed.surviving(row, base, K)
    now = s * ((1 + FEE) * base["buys"] + (1 - FEE) * base["sells"])
    exit_loss = s * (1 - FEE) * residual
    initial = feed.slacks(row, base, K, feed.SHOCK, feed.sale_cost(FEE_BP, 0))
    drops = tuple(a - b for a, b in zip(initial, slacks, strict=True))
    if fixed["cost"] - base["cost"] != now or drops != (now, now + exit_loss, now / 10, 4 * now / 5):
        raise ValueError("SLACK_SPLIT")
    return {"now": now, "exit": exit_loss}


def _validate(row, sized, wipe, bp):
    z = feed.sale_cost(FEE_BP, bp)
    for result, shock in ((sized, feed.SHOCK), (wipe, feed.ONE)):
        p = result["plan"]
        if p is None:
            if result["status"] != "STOP":
                raise ValueError("PLAN_STATUS")
            continue
        if min(feed.slacks(row, p, K, shock, z)) < 0:
            raise ValueError("GUARD_CHECK")
        expected = "FULL" if p["scale"] == result["cap"]["scale"] else "CUT"
        if result["status"] != expected:
            raise ValueError("PLAN_STATUS")

    revised, base, complete = sized["plan"], row["guard"], wipe["plan"]
    if revised is not None and (base is None or revised["scale"] > base["scale"]):
        raise ValueError("COST_MONOTONICITY")
    if complete is not None and (revised is None or complete["scale"] > revised["scale"]):
        raise ValueError("WIPE_ORDER")


def examine(row):
    steps = {}
    for bp in GRID:
        sized, fixed, slacks = _trial(row, bp)
        wipe = feed.size(row, K, feed.ONE, FEE_BP, bp)
        _validate(row, sized, wipe, bp)
        if bp == 0 and (
            sized["plan"] != row["guard"] or sized["status"] != row["status"] or wipe["plan"] != row["wipe"]
        ):
            raise ValueError("BASELINE_CHECK")
        steps[bp] = {
            "guard": sized, "wipe": wipe, "fixed": slacks, "loss": fixed_loss(row, bp, fixed, slacks),
        }
    return {"row": row, "steps": steps}


def aggregate(cases, book, bp):
    statuses, wipe_status = Counter(), Counter()
    failures = Counter()
    original_stop = paired = reduced = new_stop = common_wipe = larger = guard_only = 0

    for case in cases:
        step = case["steps"][bp]
        guard, wipe = step["guard"]["plan"], step["wipe"]["plan"]
        fixed = step["fixed"]
        statuses[step["guard"]["status"]] += 1
        wipe_status[step["wipe"]["status"]] += 1
        if fixed is None:
            original_stop += 1
        else:
            pattern = tuple(k for k, s in zip(LIMITS, fixed, strict=True) if s < 0)
            failures[pattern] += 1
            if guard is None:
                new_stop += 1
            else:
                paired += 1
                reduced += guard["stock"] < case["row"]["guard"]["stock"]
        if guard is not None and wipe is not None:
            common_wipe += 1
            larger += guard["stock"] > wipe["stock"]
        elif guard is not None:
            guard_only += 1

    nonpass = {pattern: n for pattern, n in failures.items() if pattern}
    rates = {
        "book": book, "slip_bp": bp, "price_percent": bp / 100, "months": len(cases),
        "full": statuses["FULL"], "cut": statuses["CUT"], "stop": statuses["STOP"],
        "original_stop": original_stop, "fixed_pass": failures[()], "fixed_fail": sum(nonpass.values()),
        **{f"fail_{k}": sum(n for pattern, n in nonpass.items() if k in pattern) for k in LIMITS},
        "multiple_fail": sum(n for pattern, n in nonpass.items() if len(pattern) > 1),
        "paired": paired, "reduced": reduced, "new_stop": new_stop,
        "wipe_stop": wipe_status["STOP"], "paired_wipe": common_wipe, "above_wipe": larger,
        "guard_only": guard_only,
    }
    patterns = [
        {"book": book, "slip_bp": bp, "price_percent": bp / 100, "pattern": "+".join(pattern) or "PASS", "months": n}
        for pattern, n in sorted(failures.items())
    ]
    return rates, patterns
