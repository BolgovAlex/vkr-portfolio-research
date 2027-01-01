"""Границы видимого исполнения по одному агрегату в центах"""

from collections import Counter, defaultdict
from fractions import Fraction

from r201 import feed


METHODS = ("p0", "counts_only", "with_sum")
STATUSES = (feed.PASS, feed.FAIL, feed.UNKNOWN)


def _runs(lower, qty, slack):
    if qty == 0:
        return []
    rise, raised = divmod(slack, qty)
    rows = [[lower + rise, qty - raised]]
    if raised:
        rows.append([lower + rise + 1, raised])
    return rows


def _witness(n, total, cap, upper, accepted):
    expensive = n - accepted
    slack = total - accepted - expensive * (cap + 1)
    cheap_slack = min(slack, accepted * (min(cap, upper) - 1))
    return _runs(1, accepted, cheap_slack) + _runs(cap + 1, expensive, slack - cheap_slack)


def _outer_hi(c, visible_hi):
    return c["q_hi"] if c["tail"] and visible_hi == c["q10"] else visible_hi


def interval(c):
    """Доказанные видимые границы и свидетели при зафиксированном лимите"""
    feed.require(c is not None, "нет пары", feed.UNKNOWN)
    feed.require(type(c) is dict, "формат пары")
    try:
        feed.validate(c)
    except KeyError:
        raise ValueError("UNKNOWN неполная пара") from None

    n, total, cap = c["n"], c["ticks"], c["cap"]
    upper = c["width"] - int(c["tail"])
    first = c["q0"]
    if n == 0 or cap == 0:
        lo = hi = count_lo = count_hi = 0
    elif cap >= upper:
        lo = hi = count_lo = count_hi = n
    else:
        lo = max(0, n - (total - n) // cap)
        hi = min(n, (n * upper - total) // (upper - cap))
        count_lo, count_hi = 0, n
    feed.require(0 <= lo <= hi <= n, "нет допустимого распределения")

    visible_lo, visible_hi = first + lo, first + hi
    quantity_lo, quantity_hi = first + count_lo, first + count_hi
    hi_all = _outer_hi(c, visible_hi)
    return {
        "visible_lo": visible_lo,
        "visible_hi": visible_hi,
        "lo": visible_lo,
        "hi": hi_all,
        "full": feed.status(c, visible_lo, hi_all),
        "witness_lo": _witness(n, total, cap, upper, lo),
        "witness_hi": _witness(n, total, cap, upper, hi),
        "counts_only_lo": quantity_lo,
        "counts_only_hi": quantity_hi,
        "counts_only_full": feed.status(c, quantity_lo, _outer_hi(c, quantity_hi)),
    }


def _full_counts(rows):
    counts = {}
    for method in METHODS:
        grouped = Counter(row[method] for row in rows)
        counts[method] = {status: grouped[status] for status in STATUSES}
    return counts


def _arrivals(rows):
    total_quantity = sum(row["quantity_width"] for row in rows)
    total_visible = sum(row["visible_width"] for row in rows)
    removed = total_quantity - total_visible
    return dict(
        n=len(rows),
        full=_full_counts(rows),
        lower_raised=sum(row["lower_gain"] > 0 for row in rows),
        upper_lowered=sum(row["upper_gain"] > 0 for row in rows),
        narrower=sum(row["visible_width"] < row["quantity_width"] for row in rows),
        collapsed=sum(row["quantity_width"] > 0 and row["visible_width"] == 0 for row in rows),
        counts_only_width_sum=total_quantity,
        with_sum_width_sum=total_visible,
        width_removed=removed,
        width_removed_share=str(Fraction(removed, total_quantity)) if total_quantity else None,
    )


def _tasks(rows):
    return dict(
        n=len(rows),
        full=_full_counts(rows),
        new_certain_vs_p0=sum(row["p0"] != feed.PASS and row["with_sum"] == feed.PASS for row in rows),
        new_certain_vs_counts=sum(row["counts_only"] != feed.PASS and row["with_sum"] == feed.PASS for row in rows),
    )


def _by(rows, field, summarize):
    groups = defaultdict(list)
    for row in rows:
        groups[row[field]].append(row)
    return {str(key): summarize(values) for key, values in sorted(groups.items())}


def _largest(rows):
    return {
        method: max((row["shares"] for row in rows if row[method] == feed.PASS), default=None)
        for method in METHODS
    }


def study():
    """Один проход по готовым агрегатам и отдельная сводка трех задержек"""
    cases, arrivals = {}, []
    tasks = defaultdict(dict)
    for _, rows in feed.groups():
        for c in rows:
            outcome = interval(c)
            cases[c["id"]] = outcome
            row = dict(
                signal_id=c["signal_id"], side=c["side"], shares=c["shares"], delay_ms=c["delay_ms"],
                p0=feed.status(c, c["q0"], c["q0"]),
                counts_only=outcome["counts_only_full"], with_sum=outcome["full"],
                quantity_width=outcome["counts_only_hi"] - outcome["counts_only_lo"],
                visible_width=outcome["visible_hi"] - outcome["visible_lo"],
                lower_gain=outcome["visible_lo"] - outcome["counts_only_lo"],
                upper_gain=outcome["counts_only_hi"] - outcome["visible_hi"],
            )
            arrivals.append(row)
            tasks[c["signal_id"], c["shares"]][c["delay_ms"]] = row

    comparisons = []
    for (signal, shares), group in tasks.items():
        feed.require(set(group) == set(feed.DELAYS), "не все задержки", feed.UNKNOWN)
        comparisons.append(dict(
            signal_id=signal, side=group[feed.DELAYS[0]]["side"], shares=shares,
            **{method: feed.all_delays([group[d][method] for d in feed.DELAYS]) for method in METHODS},
        ))

    return {
        "cases": cases,
        "summary": {
            "arrivals": {
                "overall": _arrivals(arrivals),
                "by_side": _by(arrivals, "side", _arrivals),
                "by_shares": _by(arrivals, "shares", _arrivals),
                "by_delay_ms": _by(arrivals, "delay_ms", _arrivals),
            },
            "all_delays": {
                "overall": _tasks(comparisons),
                "by_side": _by(comparisons, "side", _tasks),
                "by_shares": _by(comparisons, "shares", _tasks),
            },
            "largest_certain_by_signal": _by(comparisons, "signal_id", _largest),
        },
    }
