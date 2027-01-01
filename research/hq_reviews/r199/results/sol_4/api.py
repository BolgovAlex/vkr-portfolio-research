"""Последний допустимый пакет с общим множителем целых покупок"""

from fractions import Fraction

from r199 import feed


def _scale(full, numerator, denominator):
    return {
        name: qty
        for name, count in full.items()
        if (qty := count * numerator // denominator)
    }


def _last_on_grid(s, r, full, empty):
    # Два разных порога с такими знаменателями отстоят минимум на 1 / max(full)^2
    scale = 1 << (2 * max(full.values()).bit_length())
    lo, hi = 0, scale
    buys, accepted = {}, empty
    while hi - lo > 1:
        middle = (lo + hi) // 2
        candidate = _scale(full, middle, scale)
        point = feed.evaluate(s, r, candidate)
        if point["ok"]:
            lo, buys, accepted = middle, candidate, point
        else:
            hi = middle
    return buys, accepted


def _slacks(point):
    return point["margins"] | {"CASH": point["free"], "NAV": point["nav"]}


def _rejection(alpha, buys, point, previous=None, accepted=None):
    slacks = _slacks(point)
    violations = {name: value for name, value in slacks.items() if value < 0}
    if slacks["NAV"] == 0:
        violations["NAV"] = 0
    previous_buys = previous or {}
    previous_slacks = _slacks(accepted) if accepted is not None else None
    return {
        "alpha": feed.ratio(alpha),
        "buys": buys,
        "added": {
            name: qty - previous_buys.get(name, 0)
            for name, qty in buys.items()
            if qty > previous_buys.get(name, 0)
        },
        "violations": violations,
        "previous": (
            {name: previous_slacks.get(name) for name in violations}
            if previous_slacks is not None else None
        ),
    }


def _reduction(full, buys, full_point, accepted):
    by_name = {name: q - buys.get(name, 0) for name, q in full.items() if q > buys.get(name, 0)}
    shares = sum(by_name.values())
    turnover = full_point["turnover"] - accepted["turnover"]
    fractions = {
        "share_fraction": feed.ratio(Fraction(shares, sum(full.values()))) if full else None,
        "turnover_fraction": feed.ratio(Fraction(turnover, full_point["turnover"])) if full else None,
    }
    if not full:
        fractions["reason"] = "EMPTY_QUEUE"
    return {"by_name": by_name, "shares": shares, "turnover": turnover} | fractions


def proportional(s, r):
    """Вернуть точные границы множителя и первое препятствие на подготовленном шаге"""
    unavailable = {
        "buys": None, "turnover": None, "reserve": None,
        "left": None, "right": None, "right_closed": None,
    }
    try:
        feed.validate(s, r)
    except ValueError as exc:
        status, _, reason = str(exc).partition(" ")
        if status == "UNKNOWN":
            return {"status": "UNKNOWN", "feasible": None, "reason": reason} | unavailable
        raise ValueError("STOP") from None

    empty = feed.evaluate(s, r, {})
    if not empty["ok"]:
        return {
            "status": "PASS",
            "feasible": False,
            "reason": "EMPTY_INFEASIBLE",
            "first_rejected": _rejection(0, {}, empty),
        } | unavailable

    full = dict(sorted(feed.initial(s).items()))
    full_point = feed.evaluate(s, r, full) if full else empty
    first_rejected = None
    if full_point["ok"]:
        buys, accepted = full, full_point
        left, right, right_closed = (1 if full else 0), 1, True
    else:
        buys, accepted = _last_on_grid(s, r, full, empty)
        left = max(Fraction(buys.get(name, 0), q) for name, q in full.items())
        right = min(Fraction(buys.get(name, 0) + 1, q) for name, q in full.items() if buys.get(name, 0) < q)
        right_closed = False

        next_buys = _scale(full, right.numerator, right.denominator)
        bad = feed.evaluate(s, r, next_buys)
        first_rejected = _rejection(right, next_buys, bad, buys, accepted)

    return {
        "status": "PASS",
        "feasible": True,
        "buys": buys,
        "turnover": accepted["turnover"],
        "reserve": accepted["reserve"],
        "free": accepted["free"],
        "left": feed.ratio(left),
        "right": feed.ratio(right),
        "right_closed": right_closed,
        "first_rejected": first_rejected,
        "reduction": _reduction(full, buys, full_point, accepted),
    }


def _category(row):
    if row["status"] == "UNKNOWN":
        return "unknown"
    if not row["feasible"]:
        return "infeasible"
    if row["first_rejected"] is not None:
        return "trimmed_nonempty" if row["buys"] else "trimmed_to_empty"
    return "full_nonempty" if row["buys"] else "empty_queue_ok"


def study():
    """Выполнить один расчет для каждого режима и радиуса из общего входа"""
    cases = {}
    counts = {
        str(r): dict.fromkeys(
            ("full_nonempty", "trimmed_nonempty", "trimmed_to_empty", "empty_queue_ok", "infeasible", "unknown"), 0
        )
        for r in feed.RADII
    }
    for key, s, r in feed.cases():
        result = proportional(s, r)
        cases[key] = result
        counts[str(r)][_category(result)] += 1
    return {"cases": cases, "summary": {"by_radius": counts}}
