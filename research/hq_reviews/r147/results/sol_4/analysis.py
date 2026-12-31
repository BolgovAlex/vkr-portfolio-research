"""Вложения, оборот и запас для двух способов сокращения"""

from collections import Counter
from fractions import Fraction

from r147 import feed
from r147.results.sol_4.api import LIMITS, METHODS, SLIP_BP, _plans

EPS = Fraction(1, 10**10)


def fixed_loss(base, stressed):
    """Разделение потери запаса D2 при неизменном векторе"""
    _, v0 = feed.rates(0)
    _, v1 = feed.rates(SLIP_BP)
    extra_cost = stressed["cost"] - base["cost"]
    exit_extra = (v1 - v0) * feed.KEEP * (base["stock"] - base["high"])
    drops = tuple(a - b for a, b in zip(base["margins"], stressed["margins"], strict=True))
    if drops != (extra_cost, extra_cost + exit_extra, extra_cost / 10, 4 * extra_cost / 5):
        raise ValueError("FIXED_LOSS")
    return {"now": extra_cost, "exit": exit_extra}


def _reversals(c, before, after):
    changes = tuple((x - old, y - old) for old, x, y in zip(c, before["q"], after["q"], strict=True))
    return any(x > EPS and y < -EPS for x, y in changes), any(x < -EPS and y > EPS for x, y in changes)


def effects(row, new, fixed):
    clip, ray = (new[arm] for arm in METHODS)
    expense_buy = clip["buys"] - ray["buys"]
    expense_sell = clip["sells"] - ray["sells"]
    stock = clip["stock"] - ray["stock"]
    high = clip["high"] - ray["high"]
    cost = clip["cost"] - ray["cost"]
    u, v = feed.rates(SLIP_BP)
    d2 = clip["margins"][1] - ray["margins"][1]
    if (
        stock != expense_buy - expense_sell
        or cost != u * expense_buy + v * expense_sell
        or d2 != -cost - stock + feed.KEEP * (1 - v) * (stock - high)
    ):
        raise ValueError("DECOMPOSITION")

    baseline = row["clip"]["stock"] - row["ray"]["stock"]
    losses = fixed_loss(row["clip"], fixed["clip"])
    return {
        "extra": stock, "extra_change": stock - baseline, "buys_gap": expense_buy, "sells_gap": expense_sell,
        "cost_gap": cost, "D2_gap": d2, "frozen_cost_loss": losses["now"], "frozen_exit_loss": losses["exit"],
    }


def examine(row):
    new, fixed = _plans(row)
    a = feed.point(row, new["a"], SLIP_BP)
    if min(a["margins"][2:]) < 0:
        raise ValueError("COMMON_CAP")
    cap0, cap1 = sum(row["a"], feed.ZERO), a["stock"]
    if cap1 > cap0 or (row["status"] == "STOP" and new["status"] != "STOP"):
        raise ValueError("PRICE_MONOTONICITY")

    for arm in METHODS:
        plan = new[arm]
        if (plan is None) != (new["status"] == "STOP"):
            raise ValueError("PLAN_STATUS")
        if plan is not None and (
            min(plan["margins"]) < 0 or any(q > a for q, a in zip(plan["q"], new["a"], strict=True))
        ):
            raise ValueError("PROTECTED_PLAN")
        if fixed[arm] is not None:
            fixed_loss(row[arm], fixed[arm])

    ready = row["status"] != "STOP" and new["status"] != "STOP"
    metrics = effects(row, new, fixed) if ready else None
    if metrics is not None and metrics["extra"] < 0:
        raise ValueError("EXTRA_NEGATIVE")
    flips = {
        arm: any(_reversals(row["c"], row[arm], new[arm])) for arm in METHODS
    } if ready else dict.fromkeys(METHODS, False)
    between = _reversals(row["c"], new["ray"], new["clip"]) if ready else (False, False)
    return {
        "row": row, "new": new, "fixed": fixed, "effects": metrics,
        "cap_shrunk": cap1 < cap0, "flips": flips, "between": between,
    }


def aggregate(cases, book):
    statuses = Counter(case["new"]["status"] for case in cases)
    comparable = [case for case in cases if case["effects"] is not None]
    active = [case for case in comparable if case["row"]["ready"]]
    e0 = [c["row"]["clip"]["stock"] - c["row"]["ray"]["stock"] for c in comparable]
    e1 = [c["effects"]["extra"] for c in comparable]
    row = {
        "book": book, "months": len(cases), "ready": sum(c["row"]["ready"] for c in cases),
        "old_stop": sum(c["row"]["status"] == "STOP" for c in cases),
        "new_stop": sum(c["row"]["status"] != "STOP" and c["new"]["status"] == "STOP" for c in cases),
        "full": statuses["FULL"], "cut": statuses["CUT"], "stop": statuses["STOP"],
        "cap_shrunk": sum(c["cap_shrunk"] for c in cases),
        "paired": len(comparable), "active_paired": len(active),
        "positive": sum(v > 0 for v in e1), "material": sum(v > EPS for v in e1),
        "base_material": sum(v > EPS for v in e0),
        "persisted": sum(a > EPS and b > EPS for a, b in zip(e0, e1, strict=True)),
        "lost": sum(a > EPS >= b for a, b in zip(e0, e1, strict=True)),
        "gained": sum(b > EPS >= a for a, b in zip(e0, e1, strict=True)),
        "gap_grows": sum(c["effects"]["extra_change"] > EPS for c in comparable),
        "gap_shrinks": sum(c["effects"]["extra_change"] < -EPS for c in comparable),
        "higher_cost": sum(c["effects"]["cost_gap"] > EPS for c in comparable),
        "lower_cost": sum(c["effects"]["cost_gap"] < -EPS for c in comparable),
        "higher_D2": sum(c["effects"]["D2_gap"] > EPS for c in comparable),
        "lower_D2": sum(c["effects"]["D2_gap"] < -EPS for c in comparable),
        "clip_reversed": sum(c["flips"]["clip"] for c in comparable),
        "ray_reversed": sum(c["flips"]["ray"] for c in comparable),
        "ray_buy_clip_sell": sum(c["between"][0] for c in comparable),
        "ray_sell_clip_buy": sum(c["between"][1] for c in comparable),
    }
    patterns = []
    for arm in METHODS:
        counts = Counter(
            tuple(k for k, s in zip(LIMITS, case["fixed"][arm]["margins"], strict=True) if s < 0)
            for case in cases if case["fixed"][arm] is not None
        )
        row[arm + "_fixed_pass"] = counts[()]
        row[arm + "_fixed_fail"] = sum(n for keys, n in counts.items() if keys)
        row[arm + "_fixed_multiple"] = sum(n for keys, n in counts.items() if len(keys) > 1)
        patterns.extend({"book": book, "arm": arm, "pattern": "+".join(keys) or "PASS", "months": n}
                        for keys, n in sorted(counts.items()))
    return row, patterns
