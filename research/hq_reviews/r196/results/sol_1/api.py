"""Целочисленный минимум продаж при независимой переоценке TEST."""

from dataclasses import dataclass
from fractions import Fraction
from heapq import heappop, heappush
from itertools import count
import json

from r196 import feed


@dataclass(frozen=True)
class _Problem:
    names: tuple
    units: tuple
    costs: tuple
    lower: tuple
    upper: tuple
    rows: tuple


def _problem(s, rule, r, deposit):
    names = tuple(sorted(s["old"]))
    units = tuple(s["marks"][k] * feed.CENT for k in names)
    costs = tuple(feed.cost(s["marks"][k], feed.BAND) for k in names)
    mandatory = feed.required(s, rule)
    lower = tuple(mandatory.get(k, 0) for k in names)
    upper = tuple(s["old"][k] for k in names)
    equity = sum(q * a for q, a in zip(upper, units))
    capital = s["nav"] + deposit
    den = feed.DEN
    shared = tuple(r * a - den * c for a, c in zip(units, costs))
    issue_factor = 10 * den + 8 * r
    shared_before_sales = den * capital - r * equity

    rows = []
    for i, (q, a) in enumerate(zip(upper, units)):
        own = issue_factor * a
        coeff = tuple(b + (own if j == i else 0) for j, b in enumerate(shared))
        rows.append((shared_before_sales - own * q, coeff))
    total_factor = 5 * den + r
    rows.append((
        4 * den * capital - total_factor * equity,
        tuple(total_factor * a - 4 * den * c for a, c in zip(units, costs)),
    ))
    return _Problem(names, units, costs, lower, upper, tuple(rows))


def _stats():
    return {"boxes_checked": 0, "boxes_pruned": 0, "bounds_tightened": 0,
            "nodes_popped": 0, "splits": 0, "max_queue": 0}


def _tighten(rows, lower, upper, stats):
    lo, hi = list(lower), list(upper)
    changed = True
    while changed:
        changed = False
        for offset, coeff in rows:
            best = offset + sum(c * (hi[i] if c > 0 else lo[i]) for i, c in enumerate(coeff))
            if best < 0:
                return None
            for i, c in enumerate(coeff):
                if c > 0 and hi[i] - best // c > lo[i]:
                    lo[i] = hi[i] - best // c
                elif c < 0 and lo[i] + best // -c < hi[i]:
                    hi[i] = lo[i] + best // -c
                else:
                    continue
                stats["bounds_tightened"] += 1
                changed = True
    return tuple(lo), tuple(hi)


def _ceil(n, d):
    return (n + d - 1) // d


def _priority(problem, lo, hi):
    turnover = sum(q * a for q, a in zip(lo, problem.units))
    loss = sum(q * c for q, c in zip(lo, problem.costs))
    extra = 0
    branch = None
    for offset, coeff in problem.rows:
        deficit = -(offset + sum(c * q for c, q in zip(coeff, lo)))
        if deficit <= 0:
            continue
        i = max(
            (j for j, c in enumerate(coeff) if c > 0 and hi[j] > lo[j]),
            key=lambda j: Fraction(coeff[j], problem.units[j]),
        )
        bound = _ceil(deficit * problem.units[i], coeff[i])
        if bound > extra:
            extra = bound
            pivot = min(hi[i], lo[i] + _ceil(deficit, coeff[i]))
            branch = (i, pivot)
    return (turnover + extra, loss, lo), branch


def _search(problem, lower, upper, stats):
    queue = []
    sequence = count()

    def offer(lo, hi):
        stats["boxes_checked"] += 1
        box = _tighten(problem.rows, lo, hi, stats)
        if box is None:
            stats["boxes_pruned"] += 1
            return
        lo, hi = box
        priority, branch = _priority(problem, lo, hi)
        heappush(queue, (priority, next(sequence), lo, hi, branch))
        stats["max_queue"] = max(stats["max_queue"], len(queue))

    offer(lower, upper)
    while queue:
        _, _, lo, hi, branch = heappop(queue)
        stats["nodes_popped"] += 1
        if branch is None:
            return lo
        i, pivot = branch
        stats["splits"] += 1
        offer(lo, (*hi[:i], pivot - 1, *hi[i + 1:]))
        offer((*lo[:i], pivot, *lo[i + 1:]), hi)
    return None


def _find(s, rule, r, deposit, problem, lower, upper):
    stats = _stats()
    try:
        witness = _search(problem, lower, upper, stats)
    except KeyboardInterrupt:
        return _unknown("SEARCH_INTERRUPTED", stats)
    if witness is None:
        return {"status": "PASS", "feasible": False, "sells": None,
                "turnover": None, "loss": None, "optimal": False, "stats": stats}

    sells = {k: q for k, q in zip(problem.names, witness) if q}
    check = feed.evaluate(s, rule, r, sells, deposit)
    feed.require(check["ok"], "свидетель")
    return {
        "status": "PASS", "feasible": True, "sells": sells, "optimal": True, "stats": stats,
        "turnover": check["turnover"], "loss": check["loss"], "margins": check["margins"],
    }


def _unknown(reason, stats):
    return {
        "status": "UNKNOWN", "reason": reason, "feasible": None, "sells": None,
        "turnover": None, "loss": None, "optimal": False, "stats": stats,
    }


def solve(s, rule, r, deposit=0):
    """Вернуть точный минимум или UNKNOWN при недоступном входе или прерывании."""
    try:
        feed.validate(s, rule, r, deposit)
    except ValueError as exc:
        if str(exc).startswith("UNKNOWN "):
            return _unknown("MISSING_INPUT", _stats())
        raise
    problem = _problem(s, rule, r, deposit)
    answer = _find(s, rule, r, deposit, problem, problem.lower, problem.upper)
    feed.require(answer["feasible"] is not False, "полная продажа")
    return answer


def _restricted(s, rule, r, base):
    problem = _problem(s, rule, r, 0)
    breached = {
        k for k, a, q in zip(problem.names, problem.units, problem.upper)
        if 10 * a * q > s["nav"]
    }
    lower = tuple(base.get(k, 0) for k in problem.names)
    upper = tuple(n if k in breached else q
                  for k, n, q in zip(problem.names, problem.upper, lower))
    result = _find(s, rule, r, 0, problem, lower, upper)
    if result["feasible"] is False:
        result["reason"] = "NO_FEASIBLE_RESTRICTED_PLAN"
    return {**result, "eligible_names": sorted(breached)}


def _case(s, rule, r, base):
    result = solve(s, rule, r)
    reference = feed.evaluate(s, rule, r, base)
    delta = extra = None
    if result["feasible"] is True:
        delta = {
            k: result["sells"].get(k, 0) - base.get(k, 0)
            for k in sorted(result["sells"].keys() | base.keys())
            if result["sells"].get(k, 0) != base.get(k, 0)
        }
        extra = result["turnover"] - reference["turnover"]
    return {
        **result,
        "r195": {"sells": base, "ok": reference["ok"], "turnover": reference["turnover"],
                 "added_turnover": extra, "quantity_change": delta},
        "restricted": _restricted(s, rule, r, base),
    }


def study():
    cases, cache, groups = {}, {}, {}
    for key, s, rule, r, base in feed.cases():
        signature = json.dumps((s, rule, r, base), sort_keys=True)
        if signature not in cache:
            cache[signature] = _case(s, rule, r, base)
        row = cases[key] = cache[signature]
        groups.setdefault(f"{rule}/{r}", []).append(row)
    summary = {}
    for key, group in groups.items():
        changes = [row["r195"]["added_turnover"] for row in group if row["optimal"]]
        summary[key] = {
            "cases": len(group),
            "optimal": len(changes),
            "base_passes": sum(row["r195"]["ok"] for row in group),
            "changed_sells": sum(bool(row["r195"]["quantity_change"]) for row in group),
            "max_added_turnover": max(changes, default=None),
            "restricted_impossible": sum(row["restricted"]["feasible"] is False for row in group),
        }
    return {
        "cases": cases,
        "summary": {
            "unique_inputs": len(cache),
            "main_boxes_checked": sum(row["stats"]["boxes_checked"] for row in cache.values()),
            "restricted_boxes_checked": sum(row["restricted"]["stats"]["boxes_checked"] for row in cache.values()),
            "by_rule_radius": summary,
        },
    }
