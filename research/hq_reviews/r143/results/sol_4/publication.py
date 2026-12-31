"""Открытые средние и границы с проверкой поддержки их разностей"""

from math import fsum

from r143 import feed
from r143.results.sol_4.analysis import PRICE_BPS, gains, mean

MIN_SUPPORT = 5


def difference(a, b):
    return tuple(x - y for x, y in zip(a, b, strict=True))


def support(values):
    return sum(abs(x) > feed.EPS for x in values)


def strong_or_zero(values):
    count = support(values)
    return count == 0 or count >= MIN_SUPPORT


def compatible(values, references):
    return all(
        strong_or_zero(tuple(fsum((x, sign * y)) for x, y in zip(values, other, strict=True)))
        for other in references for sign in (-1, 1)
    )


def shown(values, references, safe=True):
    n = support(values)
    if n < MIN_SUPPORT:
        return None, n, "LOW_SUPPORT"
    if not safe or not compatible(values, references):
        return None, n, "DIFFERENCE_WITHHELD"
    return round(10_000 * mean(values), 6) or 0.0, n, "OK"


def log_publication(curves):
    baseline = {c: paths[0] for c, paths in curves.items()}
    for_reference = difference(baseline["base"], baseline["equal"])
    known = [*baseline.values(), for_reference, (feed.DELTA,) * len(for_reference)]
    drags = []
    result = {}
    for control, paths in curves.items():
        for point in PRICE_BPS:
            values = paths[point]
            drag = difference(values, baseline[control])
            safe = strong_or_zero(drag) and compatible(drag, drags)
            bps, n, status = shown(values, known, safe)
            if bps is not None:
                known.append(values)
                drags.append(drag)
            result[control, point] = dict(mean_log_bps=bps, support_months=n, status=status)
    return result


def nominal_publication(source, cases):
    known = [tuple(row["groups"][side]["moved"] for row in source) for side in ("buy", "sell")]
    result = []
    for control, probes in cases.items():
        for side in ("buy", "sell"):
            values = tuple(getattr(p, side) for p in probes)
            bps, n, status = shown(values, known)
            if bps is not None:
                known.append(values)
            result.append({
                "control": control, "side": side, "mean_notional_bps_capital": bps,
                "support_months": n, "status": status,
            })
    return result


def root_publication(control, base_status, slip, probes, curves, other):
    result = {
        "control": control, "status": base_status, "price_bps": None, "price_percent": None,
        "support_months": None, "cost_support_months": None, "limit_10": None,
        "limit_80": None, "limit_any": None,
    }
    if slip is None:
        return result
    at_root = gains(probes, slip)
    cost_change = difference(at_root, curves[0])
    support_months, cost_support = support(at_root), support(cost_change)
    result.update(support_months=support_months, cost_support_months=cost_support)
    if min(support_months, cost_support, support(curves[0])) < MIN_SUPPORT:
        result["status"] = "LOW_SUPPORT"
        return result
    other_at_root = gains(other, slip)
    if not compatible(at_root, (other_at_root, *curves.values())):
        result["status"] = "DIFFERENCE_WITHHELD"
        return result
    violations = tuple(p.limits(slip) for p in probes)
    result.update(
        price_bps=round(slip * 10_000, 6), price_percent=round(slip * 100, 8),
        limit_10=sum(a for a, _ in violations), limit_80=sum(b for _, b in violations),
        limit_any=sum(a or b for a, b in violations),
    )
    return result
