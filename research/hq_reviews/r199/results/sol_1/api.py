"""Точный максимум защищенной очереди покупок на счете TEST."""

from dataclasses import dataclass
from fractions import Fraction as F

from r199 import feed


MAX_BOXES = 20_000


@dataclass(frozen=True)
class _Row:
    cap: int
    weights: tuple
    density_order: tuple


@dataclass(frozen=True)
class _Problem:
    names: tuple
    marks: tuple
    reserves: tuple
    upper: tuple
    rows: tuple


def _problem(s, r):
    names = tuple(sorted(s["buys"]))
    marks = tuple(s["marks"][k] for k in names)
    units = tuple(mark * feed.CENT for mark in marks)
    reserves = tuple(s["buys"][k][1] * (feed.CENT + feed.FEE_BP) for k in names)
    losses = tuple(c - a for c, a in zip(reserves, units))
    upper = tuple(s["buys"][k][0] for k in names)
    old = {k: q * s["marks"][k] * feed.CENT for k, q in s["old"].items()}
    equity, nav, den = sum(old.values()), s["nav"], feed.DEN
    total_factor, issue_factor = 5 * den + r, 10 * den + 8 * r

    rows = [
        (s["cash"], reserves),
        (4 * den * nav - total_factor * equity,
         tuple(4 * den * loss + total_factor * unit for loss, unit in zip(losses, units))),
    ]
    shared = tuple(den * loss + r * unit for loss, unit in zip(losses, units))
    common = den * nav - r * equity
    for name in sorted(s["old"].keys() | s["buys"].keys()):
        cap = common - issue_factor * old.get(name, 0)
        weights = tuple(
            load + (issue_factor * unit if other == name else 0)
            for other, load, unit in zip(names, shared, units)
        )
        rows.append((cap, weights))

    constraints = tuple(
        _Row(cap, w, tuple(sorted(range(len(names)), key=lambda i: F(marks[i], w[i]), reverse=True)))
        for cap, w in rows
    )
    return _Problem(names, marks, reserves, upper, constraints)


def _cost(problem, q):
    return (
        -sum(a * x for a, x in zip(problem.marks, q)),
        sum(c * x for c, x in zip(problem.reserves, q)),
        q,
    )


def _clip(rows, lo, hi):
    caps = []
    limit = list(hi)
    for row in rows:
        free = row.cap - sum(w * q for w, q in zip(row.weights, lo))
        if free < 0:
            return None
        caps.append(free)
        for i, weight in enumerate(row.weights):
            limit[i] = min(limit[i], lo[i] + free // weight)
    return tuple(limit), tuple(caps)


def _row_bound(row, free, span, marks):
    """Верхняя граница добавленного номинала в центах по одной строке."""
    value = 0
    for i in row.density_order:
        w, qty = row.weights[i], span[i]
        if qty * w > free:
            return value + free * marks[i] // w
        free -= qty * w
        value += qty * marks[i]
    return value


def _greedy(rows, caps, lo, span):
    free = list(caps)
    q = list(lo)
    for i in rows[0].density_order:
        add = min(span[i], *(left // row.weights[i] for left, row in zip(free, rows)))
        q[i] += add
        for j, row in enumerate(rows):
            free[j] -= row.weights[i] * add
    return tuple(q)


def _stats():
    return {"boxes_checked": 0, "infeasible_boxes": 0, "bound_prunes": 0,
            "upper_accepted": 0, "splits": 0, "budget": MAX_BOXES}


def _search(problem, stats):
    zero = (0,) * len(problem.names)
    best = _cost(problem, zero)
    stack = [(zero, problem.upper)]
    while stack:
        if stats["boxes_checked"] == MAX_BOXES:
            return None
        lo, hi = stack.pop()
        stats["boxes_checked"] += 1
        clipped = _clip(problem.rows, lo, hi)
        if clipped is None:
            stats["infeasible_boxes"] += 1
            continue
        hi, caps = clipped
        span = tuple(b - a for a, b in zip(lo, hi))
        lower_cost = _cost(problem, lo)
        extra = min(_row_bound(row, cap, span, problem.marks)
                    for row, cap in zip(problem.rows, caps))
        key_bound = (lower_cost[0] - extra, lower_cost[1], lo)
        if key_bound >= best:
            stats["bound_prunes"] += 1
            continue
        exceeded = None
        for row, cap in zip(problem.rows, caps):
            excess = sum(w * q for w, q in zip(row.weights, span)) - cap
            if excess > 0:
                exceeded = row, excess
                break
        if exceeded is None:
            best = min(best, _cost(problem, hi))
            stats["upper_accepted"] += 1
            continue

        best = min(best, _cost(problem, _greedy(problem.rows, caps, lo, span)))
        if key_bound >= best:
            stats["bound_prunes"] += 1
            continue
        row, excess = exceeded
        i = max(range(len(span)), key=lambda i: row.weights[i] * span[i])
        weight = row.weights[i]
        pivot = max(lo[i], hi[i] - (excess + weight - 1) // weight)
        stack.append(((*lo[:i], pivot + 1, *lo[i + 1:]), hi))
        stack.append((lo, (*hi[:i], pivot, *hi[i + 1:])))
        stats["splits"] += 1
    return best


def _empty(status, reason, feasible, stats):
    return {
        "status": status, "reason": reason, "feasible": feasible, "optimal": False,
        "buys": None, "turnover": None, "reserve": None, "stats": stats,
    }


def _verified(s, r, buys, stats, certificate, objective=None):
    point = feed.evaluate(s, r, buys)
    feed.require(point["ok"], "свидетель")
    if objective is not None:
        minus, reserve, quantities = feed.objective(s, buys)
        feed.require(objective == (minus // feed.CENT, reserve, quantities), "цель")
    return {
        "status": "PASS", "feasible": True, "optimal": True, "buys": buys,
        "turnover": point["turnover"], "reserve": point["reserve"], "free": point["free"],
        "margins": point["margins"], "stats": stats, "certificate": certificate,
    }


def solve(s, r):
    """Максимизировать номинал допустимых целых покупок при нулевом взносе."""
    stats = _stats()
    try:
        feed.validate(s, r)
    except ValueError as exc:
        if str(exc).startswith("UNKNOWN "):
            return _empty("UNKNOWN", "MISSING_INPUT", None, stats)
        raise
    empty = feed.evaluate(s, r, {})
    if not empty["ok"]:
        return {
            **_empty("PASS", "EMPTY_BREACH", False, stats),
            "empty_margins": empty["margins"],
        }
    initial = feed.initial(s)
    if feed.evaluate(s, r, initial)["ok"]:
        return _verified(s, r, initial, stats, "FULL_QUEUE")
    problem = _problem(s, r)
    try:
        objective = _search(problem, stats)
    except KeyboardInterrupt:
        return _empty("UNKNOWN", "SEARCH_INTERRUPTED", None, stats)
    if objective is None:
        return _empty("UNKNOWN", "SEARCH_BUDGET", None, stats)
    buys = {name: q for name, q in zip(problem.names, objective[2]) if q}
    return _verified(s, r, buys, stats, "BOX_BOUNDS", objective)


def study():
    cases, groups = {}, {}
    for key, s, r in feed.cases():
        result = solve(s, r)
        initial = feed.initial(s)
        initial_cost = feed.objective(s, initial)
        comparison = {"initial_turnover": -initial_cost[0], "initial_reserve": initial_cost[1],
                      "removed_turnover": None, "removed": None, "max_removed_share": None}
        if result["optimal"]:
            kept = result["buys"]
            removed = {k: q - kept.get(k, 0) for k, q in initial.items() if q > kept.get(k, 0)}
            turnover_cut = -initial_cost[0] - result["turnover"]
            share = None
            if removed:
                biggest = max(s["marks"][k] * feed.CENT * q for k, q in removed.items())
                share = feed.ratio(F(biggest, turnover_cut))
            comparison.update(removed_turnover=turnover_cut, removed=removed, max_removed_share=share)
        cases[key] = {**result, "queue_comparison": comparison}
        if r == 100 and result["optimal"]:
            cases[key]["orders"] = {k: [q, s["buys"][k][1]] for k, q in result["buys"].items()}
        groups.setdefault(str(r), []).append(cases[key])

    return {
        "cases": cases,
        "summary": {
            "by_radius": {
                r: {
                    "n": len(rows),
                    "optimal": sum(row["optimal"] for row in rows),
                    "infeasible": sum(row["feasible"] is False for row in rows),
                    "unknown": sum(row["status"] == "UNKNOWN" for row in rows),
                    "trimmed": sum(bool(row["queue_comparison"]["removed"]) for row in rows),
                    "max_removed_turnover": max(
                        (row["queue_comparison"]["removed_turnover"] for row in rows if row["optimal"]),
                        default=None,
                    ),
                    "boxes_checked": sum(row["stats"]["boxes_checked"] for row in rows),
                }
                for r, rows in groups.items()
            },
        },
    }
