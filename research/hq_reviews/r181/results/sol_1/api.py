"""Границы состава по размерам множеств целей R133"""

from collections import Counter

from r181 import feed


def allocation(s, g):
    """Экран решения использует только признаки, доступные на сигнале"""
    feed.require(g in feed.GROUPS, "Группа книг")
    size = s["size"]
    positive = {b: s["books"][b]["positive"] for b in g}
    phases = [s["books"][b]["prior"] for b in g]
    feed.require(type(size) is int and size >= 0, "Размер корзины")
    feed.require(
        all(type(n) is int and 0 <= n <= size for n in positive.values()),
        "Число целей вне размера корзины",
    )
    feed.require(all(phase in ("STRICT", "FLAT") for phase in phases), "Фаза на входе")
    minimum = min(positive.values())
    maximum = max(positive.values())
    total = sum(positive.values())
    return {
        "all_active": minimum > 0,
        "all_strict": all(phase == "STRICT" for phase in phases),
        "minimum": minimum,
        "maximum": maximum,
        "total": total,
        "basket_size": size,
        "positive": positive,
        "spread": maximum - minimum,
        "intersection": [max(0, total - (len(g) - 1) * size), minimum],
        "union": [maximum, min(size, total)],
    }


def _extreme(samples, measure):
    witness = max(samples, key=lambda item: measure(item[1]), default=None)
    if witness is None:
        return None
    day, state = witness
    return {
        "day": day,
        "value": measure(state),
        "basket_size": state["basket_size"],
        "positive": state["positive"],
        "intersection": state["intersection"],
        "union": state["union"],
    }


def _summary(calendar, scope, group):
    samples = [(row["day"], row["allocation"][group]) for row in scope]
    states = [state for _, state in samples]
    phases = Counter(
        (
            row["allocation"][group]["all_strict"],
            all(row["phase"][b] == "STRICT" for b in group),
        )
        for row in scope
    )
    profile = feed.profile(calendar, [day for day, _ in samples])
    all_active = sum(state["all_active"] for state in states)
    none_active = sum(state["maximum"] == 0 for state in states)
    return {
        "calendar": profile,
        "ready": sum(row["ready"] for row in scope),
        "all_active": all_active,
        "none_active": none_active,
        "mixed_activity": len(scope) - all_active - none_active,
        "strict_in": phases[True, True] + phases[True, False],
        "strict_out": phases[True, True] + phases[False, True],
        "first_dependent": phases[True, False],
        "total_targets": sum(state["total"] for state in states),
        "sum_union_bounds": [sum(state["union"][i] for state in states) for i in (0, 1)],
        "intersection_guaranteed": sum(state["intersection"][0] > 0 for state in states),
        "intersection_zero_possible": sum(
            state["intersection"][0] == 0 < state["intersection"][1] for state in states
        ),
        "intersection_exact": sum(lo == hi for lo, hi in (s["intersection"] for s in states)),
        "union_exact": sum(lo == hi for lo, hi in (s["union"] for s in states)),
        "full_basket_required": sum(
            state["union"][0] == state["basket_size"] > 0 for state in states
        ),
        "full_basket_possible": sum(
            state["union"][1] == state["basket_size"] > 0 for state in states
        ),
        "max_spread": _extreme(samples, lambda state: state["spread"]),
        "widest_intersection": _extreme(
            samples, lambda state: state["intersection"][1] - state["intersection"][0]
        ),
        "widest_union": _extreme(samples, lambda state: state["union"][1] - state["union"][0]),
    }


def study():
    rows = []
    for row in feed.cases():
        s = row["signal"]
        rows.append(
            {
                "day": row["day"],
                "end": row["end"],
                "ready": s["ready"],
                "nominal": row["nominal"],
                "prior": {b: s["books"][b]["prior"] for b in feed.BOOKS},
                "phase": {b: row["after"][b]["phase"] for b in feed.BOOKS},
                "allocation": {g: allocation(s, g) for g in feed.GROUPS},
            }
        )

    summary = {}
    for g in feed.GROUPS:
        scopes = {
            "all": rows,
            "active": [row for row in rows if row["allocation"][g]["all_active"]],
            "nominal": [row for row in rows if row["nominal"]],
        }
        summary[g] = {}
        for name, scope in scopes.items():
            strict = [row for row in scope if row["allocation"][g]["all_strict"]]
            remaining = [row for row in scope if not row["allocation"][g]["all_strict"]]
            summary[g][name] = {
                "overall": _summary(rows, scope, g),
                "STRICT": _summary(rows, strict, g),
                "FLAT": _summary(rows, remaining, g),
            }
    return {"rows": rows, "groups": summary}
