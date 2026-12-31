"""Агрегаты по общим сценариям без индивидуальных входов"""

from collections import Counter
from collections.abc import Iterator

from r132.results.sol_2.api import PAIRS, VALUES, bps, outcome_order, sign
from r132.results.sol_2.driver import BOOKS, HORIZONS, SOLVE_LIMIT


LABELS = {-1: "LOSS", 0: "FLAT", 1: "DOUBLE"}


def controls(control):
    for end, months, _ in HORIZONS:
        for book in BOOKS:
            state = control["checkpoints"].get(end, {}).get(book)
            yield dict(book=book, end=end, months=months if state else None,
                       nav=state.nav if state else None, substitutions=state.substitutions if state else None)


def size(vector):
    return sum(value != 0 for value in vector)


def pattern(vector):
    return "/".join(str(vector.count(value)) for value in VALUES)


def finished_nav(accounts, vector):
    return {book: accounts[vector, book].nav for book in BOOKS if (vector, book) in accounts}


def gap(nav, a, b):
    return bps(nav[a], nav[b]) if a in nav and b in nav else None


def bound(points, which):
    if not points:
        return None, None, None
    value = which(delta for _, delta in points)
    witnesses = [vector for vector, delta in points if delta == value]
    grouped = sorted({pattern(vector) for vector in witnesses})
    return value, len(witnesses), "|".join(grouped)


def subtract(x, y):
    return None if x is None or y is None else x - y


def pair_range(variants, baseline) -> Iterator[dict]:
    for a, b in PAIRS:
        points = [(vector, bps(nav[a], nav[b])) for vector, nav in variants.items() if a in nav and b in nav]
        low, low_n, low_patterns = bound(points, min)
        high, high_n, high_patterns = bound(points, max)
        origin = gap(baseline, a, b)
        signs = Counter(sign(d) for _, d in points)
        switches = [size(vector) for vector, d in points if origin is not None and sign(d) * sign(origin) == -1]
        yield dict(
            pair=f"{a}/{b}", total=len(variants), complete=len(points), stop=len(variants) - len(points),
            negative=signs[-1], tie=signs[0], positive=signs[1], control_bps=origin,
            min_bps=low, max_bps=high, min_effect_bps=subtract(low, origin), max_effect_bps=subtract(high, origin),
            min_attained=low_n, min_patterns=low_patterns, max_attained=high_n, max_patterns=high_patterns,
            strict_switches=len(switches) if origin is not None else None,
            min_nonzero_for_switch=min(switches) if switches else None,
        )


def orders(variants, baseline):
    base = outcome_order(baseline) if len(baseline) == len(BOOKS) else None
    observed, leaders_summary = {}, {}
    stats: dict = dict(complete=0, stop=0, tied=0, strict_switches=0, leader_switches=0, leader_ties=0,
                 min_nonzero_for_switch=None, min_nonzero_for_leader_switch=None,
                 baseline=" > ".join(base[0]) if base and 0 not in base[2] else None)
    order_sizes, leader_sizes = [], []
    for vector, nav in variants.items():
        if len(nav) != len(BOOKS):
            stats["stop"] += 1
            continue
        order, leaders, pairs = outcome_order(nav)
        stats["complete"] += 1
        stats["tied"] += int(0 in pairs)
        stats["leader_ties"] += int(len(leaders) > 1)
        if len(leaders) == 1:
            leader = leaders_summary.setdefault(leaders[0], {"vectors": 0, "min_nonzero": size(vector)})
            leader["vectors"] += 1
            leader["min_nonzero"] = min(leader["min_nonzero"], size(vector))
        strict_switch = base is not None and any(x * y == -1 for x, y in zip(pairs, base[2], strict=True))
        leader_switch = base is not None and len(base[1]) == len(leaders) == 1 and leaders != base[1]
        if strict_switch:
            order_sizes.append(size(vector))
        if leader_switch:
            leader_sizes.append(size(vector))
        # Фиксированный порядок знаков сохраняет численные ничьи
        if pairs not in observed:
            observed[pairs] = dict(order=" > ".join(order) if 0 not in pairs else "TIE",
                                   leaders="/".join(leaders), pair_signs="".join("+" if v > 0 else "-" if v < 0 else "0" for v in pairs),
                                   vectors=0, min_nonzero=size(vector))
        row = observed[pairs]
        row["vectors"] += 1
        row["min_nonzero"] = min(row["min_nonzero"], size(vector))
    stats.update(strict_switches=len(order_sizes), leader_switches=len(leader_sizes),
                 min_nonzero_for_switch=min(order_sizes, default=None),
                 min_nonzero_for_leader_switch=min(leader_sizes, default=None))
    stats["baseline_available"] = base is not None
    stats["leaders"] = leaders_summary
    if base is None:
        stats["strict_switches"] = stats["leader_switches"] = None
    return stats, sorted(observed.values(), key=lambda row: (-row["vectors"], row["pair_signs"]))


def book_ranges(data, baseline):
    for book in BOOKS:
        values = [state for (_, name), state in data["fixed"].items() if name == book]
        ranges = {}
        for attr in ("nav", "turnover", "fees", "drawdown"):
            r = [getattr(state, attr) for state in values]
            ranges[attr + "_min"] = min(r, default=None)
            ranges[attr + "_max"] = max(r, default=None)
        yield dict(book=book, complete=len(values), stop=len(data["vectors"]) - len(values),
                   control_nav=baseline.get(book), **ranges)


def as_attr(state, field):
    return getattr(state, field) if state else None


def feedback(data, budget, n):
    for case in VALUES:
        for book in BOOKS:
            key = case, book
            adaptive = data["adaptive"].get(key)
            mechanical = data["fixed"].get(((case,) * n, book))
            zero = data["adaptive"].get((0, book))
            own_nav, fixed_nav, zero_nav = [as_attr(s, "nav") for s in (adaptive, mechanical, zero)]
            change = data["first_changes"].get(key, {})
            yield dict(
                case=LABELS[case], book=book, status="OK" if adaptive else "STOP", solve_calls=budget.calls[key],
                months=as_attr(adaptive, "months"), substitutions=as_attr(adaptive, "substitutions"),
                nav=own_nav, fixed_nav=fixed_nav, zero_nav=zero_nav,
                difference_vs_fixed_usd=subtract(own_nav, fixed_nav), difference_vs_zero_usd=subtract(own_nav, zero_nav),
                turnover=as_attr(adaptive, "turnover"), fixed_turnover=as_attr(mechanical, "turnover"),
                fee_usd=as_attr(adaptive, "fees"), fixed_fee_usd=as_attr(mechanical, "fees"),
                drawdown=as_attr(adaptive, "drawdown"),
                first_target_vs_fixed=change.get("target_vs_fixed", "NONE" if adaptive and mechanical else None),
                first_nav_end_vs_fixed=change.get("nav_vs_fixed", "NONE" if adaptive and mechanical else None),
                first_target_vs_zero=change.get("target_vs_zero", "NONE" if adaptive and zero else None),
                first_nav_end_vs_zero=change.get("nav_vs_zero", "NONE" if adaptive and zero else None),
            )


def feedback_pairs(data, n):
    adaptive = {
        case: {book: data["adaptive"][case, book].nav for book in BOOKS if (case, book) in data["adaptive"]}
        for case in VALUES
    }
    for case in VALUES:
        mechanical = finished_nav(data["fixed"], (case,) * n)
        for a, b in PAIRS:
            value = gap(adaptive[case], a, b)
            control = gap(adaptive[0], a, b)
            fixed = gap(mechanical, a, b)
            yield dict(
                case=LABELS[case], pair=f"{a}/{b}", status="OK" if value is not None else "STOP",
                adaptive_bps=value, fixed_bps=fixed, zero_bps=control,
                feedback_bps=subtract(value, fixed), effect_vs_zero_bps=subtract(value, control),
                sign=sign(value) if value is not None else None,
            )


def make_report(base, data, budget, missing_ends):
    n = len(missing_ends)
    variants = {vector: finished_nav(data["fixed"], vector) for vector in data["vectors"]}
    baseline = variants[(0,) * n]
    p = list(pair_range(variants, baseline))
    order_detail, attained = orders(variants, baseline)
    feedback_rows = list(feedback(data, budget, n))
    feedback_detail = list(feedback_pairs(data, n))
    issue_counts = Counter(
        (row["day"], row["stage"], row["reason"], row["book"] or "ALL") for row in base["issues"] + data["issues"]
    )
    plan_ok = data["signals"] == 30
    zero_ok = plan_ok and len(baseline) == len(BOOKS) and all((0, book) in data["adaptive"] for book in BOOKS)
    result = {
        "status": "STOP" if issue_counts or not plan_ok else "OK_CONDITIONAL",
        "control": {"signals": base["signals"], "ready": base["ready"], "max_error": base["max_error"]},
        "missing_ends": missing_ends, "grid": {"vectors": len(variants), "max_book_results": len(variants) * len(BOOKS),
                                             "book_results": len(data["fixed"]), "order": order_detail},
        "pairs": p, "feedback": {
            "signals": data["signals"], "new_signals_per_variant": max(0, data["signals"] - 1),
            "zero_status": "OK" if zero_ok else "STOP", "max_error": data["max_error"],
            "solve_calls": budget.calls.total(), "solve_limit": SOLVE_LIMIT, "books": feedback_rows,
        },
        "issues": [dict(day=day, stage=stage, reason=why, book=book, count=count)
                   for (day, stage, why, book), count in sorted(issue_counts.items())],
        "historical_availability": "UNKNOWN", "execution": "STOP",
    }
    return result, dict(
        control=list(controls(base)), pairs=p, order_counts=attained, book_ranges=list(book_ranges(data, baseline)),
        feedback=feedback_rows, feedback_pairs=feedback_detail,
    )
