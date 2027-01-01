"""Приоритет цен, нулевых количеств и переноса по открытым агрегатам"""

from decimal import Decimal, localcontext
from fractions import Fraction

from r182 import feed


_ZERO = Fraction(0)
_PP = Fraction(feed.PP)


def _decimal(q, digits=6):
    with localcontext() as ctx:
        ctx.prec = 60
        return f"{Decimal(q.numerator) / Decimal(q.denominator):.{digits}f}"


def _endpoint(q, upper, digits):
    if q is None:
        return None
    scaled = q * 10**digits
    signed = -scaled if upper else scaled
    rounded = signed.numerator // signed.denominator
    if upper:
        rounded = -rounded
    return _decimal(Fraction(rounded, 10**digits), digits)


def _bounds(low, high, digits=6):
    return dict(low=_endpoint(low, False, digits), high=_endpoint(high, True, digits))


def _budget_interval(value, count=None):
    value = Fraction(value)
    feed.require(0 <= value <= 100, "Процент назначений")
    lower = max(_ZERO, value - _PP)
    if count == 0:
        feed.require(lower == 0, "Доля при нулевом счетчике")
        return _ZERO, _ZERO
    return lower, min(Fraction(100), value + _PP)


def _dominates(first, second):
    if first[0] > second[1]:
        return True
    if first[1] <= second[0]:
        return False
    return None


def _mean_ratio(missing, zero, p, z):
    if missing == 0 or zero == 0:
        reason = "NO_TARGETS_WITHOUT_PRICE" if missing == 0 else "NO_ZERO_TARGETS"
        return dict(low=None, high=None, status=reason)
    factor = Fraction(zero, missing)
    low = factor * p[0] / z[1]
    high = factor * p[1] / z[0] if z[0] else None
    return dict(**_bounds(low, high, 2), status="BOUNDED" if high is not None else "LOWER_BOUND_ONLY")


def _resolution(p, u_upper):
    # Доля P, чей документированный перенос строго превысит верхнюю границу U
    if p[1] == 0:
        return dict(status="IMPOSSIBLE", reason="NO_PRICE_BUDGET", low=None, high=None, strict=True)
    low = 100 * u_upper / p[1]
    high = 100 * u_upper / p[0] if p[0] else (_ZERO if u_upper == 0 else None)
    if p[1] <= u_upper:
        status, reason = "IMPOSSIBLE", "U_UPPER_AT_LEAST_FULL_P"
    elif p[0] > u_upper or u_upper == 0:
        status, reason = "POSSIBLE", None
    else:
        status, reason = "UNCERTAIN", "P_INTERVAL_CROSSES_U_UPPER"
    return dict(status=status, reason=reason, **_bounds(low, high), strict=True)


def _reference_usd(scope, parts, intervals):
    """Два масштаба USD для P и Z по широкому агрегату книги"""
    cent = Fraction(feed.CENT)
    assigned, nav = (Fraction(scope.mean[k]) for k in ("assigned", "nav"))
    feed.require(nav > cent, "Входящий капитал")
    weight = (max(_ZERO, assigned - cent) / (nav + cent), (assigned + cent) / (nav - cent))
    result = {"per_100000_assigned": {}, "per_100000_incoming": {}}
    for key in ("P", "Z"):
        center = 1000 * Fraction(parts[key])
        low, high = intervals[key]
        result["per_100000_assigned"][key] = dict(
            center_approx_usd=_decimal(center, 2), **_bounds(1000 * low, 1000 * high, 2),
        )
        result["per_100000_incoming"][key] = dict(
            center_approx_usd=_decimal(center * assigned / nav, 2),
            **_bounds(1000 * low * weight[0], 1000 * high * weight[1], 2),
        )
    return result


def _all_details(b, scope):
    counts, parts = scope.counts, b.parts
    unknown = counts["transfer_unknown"]
    censored = counts["censored"]
    intervals = {
        key: _budget_interval(parts[key], count)
        for key, count in (("P", counts["missing"]), ("U", unknown + censored), ("Z", counts["zero"]), ("R", None))
    }
    p, u = intervals["P"], intervals["U"]
    return dict(
        parts_pct={
            key: dict(published=f"{parts[key]:.6f}", **_bounds(*limits))
            for key, limits in intervals.items()
        },
        price_dominates_part={key: _dominates(p, intervals[key]) for key in ("U", "Z", "R")},
        transfer=dict(
            total_unverified=unknown + censored,
            transfer_unknown=dict(count=unknown, budget_pct=_bounds(_ZERO, u[1] if unknown else _ZERO)),
            right_edge=dict(count=censored, budget_pct=_bounds(_ZERO, u[1] if censored else _ZERO)),
        ),
        p_needed_to_beat_u_upper_pct=dict(
            **_resolution(p, u[1]), u_upper_pct_assigned=_endpoint(u[1], True, 6),
        ),
        reference_usd=_reference_usd(scope, parts, intervals),
    )


def priority(b, name):
    """Сравнить частоту и денежный вес по книге и фазе входа"""
    feed.require(name in feed.SCOPES, "Фаза входа")
    scope = b.scopes[name]
    counts = scope.counts
    targets, zero, missing = (counts[k] for k in ("targets", "zero", "missing"))
    zero_pct = Fraction(scope.pct["zero_of_all_target_budget"])
    missing_pct = Fraction(scope.pct["missing_of_all_target_budget"])
    p, z = _budget_interval(missing_pct, missing), _budget_interval(zero_pct, zero)
    price_dominates = _dominates(p, z)
    count_priority = "PRICE" if missing > zero else "ZERO" if zero > missing else "TIE"
    if price_dominates:
        budget_priority = "PRICE"
    elif _dominates(z, p):
        budget_priority = "ZERO"
    else:
        budget_priority = "TIE" if p[0] == p[1] == z[0] == z[1] else "UNCERTAIN"

    comparable = count_priority != "TIE" and budget_priority in ("PRICE", "ZERO")
    result = dict(
        n=scope.n, targets=targets, zero=zero, missing=missing,
        zero_count_pct=_decimal(Fraction(100 * zero, targets)) if targets else None,
        missing_count_pct=_decimal(Fraction(100 * missing, targets)) if targets else None,
        counts_status="OK" if targets else "NO_TARGETS",
        zero_budget_pct=_decimal(zero_pct), missing_budget_pct=_decimal(missing_pct),
        price_dominates_zero=price_dominates,
        budget_pct_bounds=dict(P=_bounds(*p), Z=_bounds(*z)),
        count_priority=count_priority, budget_priority=budget_priority,
        rank_reverses=(count_priority != budget_priority) if comparable else None,
        mean_p_over_mean_z=_mean_ratio(missing, zero, p, z),
    )
    if name == "ALL":
        result["all_details"] = _all_details(b, scope)
    return result


def study():
    """Подготовить двенадцать сопоставлений и указать смены приоритета"""
    books = {
        b.key: {name: priority(b, name) for name in feed.SCOPES}
        for b in feed.cases()
    }
    reversals = [
        dict(book=book, scope=name)
        for book, scopes in books.items()
        for name, result in scopes.items()
        if result["rank_reverses"] is True
    ]
    return dict(books=books, reversals=reversals)
