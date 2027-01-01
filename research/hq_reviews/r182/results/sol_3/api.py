"""Денежное разложение опубликованных агрегатов R132"""

from fractions import Fraction
from math import ceil, floor

from r182 import feed

CAPITAL = 100_000
DISPLAY = 10**6
CENT = Fraction(feed.CENT)
PP = Fraction(feed.PP)
FEE = Fraction(feed.FEE)
FEE_BP = 10_000 * FEE


def _fixed(units):
    whole, fraction = divmod(abs(units), DISPLAY)
    return f"{'-' if units < 0 else ''}{whole}.{fraction:06d}"


def _show(value):
    return None if value is None else _fixed(round(value * DISPLAY))


def _outward(low, high):
    return [
        None if low is None else _fixed(floor(low * DISPLAY)),
        None if high is None else _fixed(ceil(high * DISPLAY)),
    ]


def _band(value, tolerance):
    return max(0, value - tolerance), value + tolerance


def _add(*bands):
    return sum(x[0] for x in bands), sum(x[1] for x in bands)


def _diff(left, right):
    return left[0] - right[1], left[1] - right[0]


def _ratio(left, right, scale):
    feed.require(right[0] > 0, "Знаменатель границ")
    values = [scale * a / b for a in left for b in right]
    return min(values), max(values)


def _common(left, right, label):
    low, high = max(left[0], right[0]), min(left[1], right[1])
    feed.require(low <= high, label)
    return low, high


def _direction(band):
    low, high = band
    if low > 0:
        return "UP"
    if high < 0:
        return "DOWN"
    return "FLAT" if low == high == 0 else "UNKNOWN"


def _threshold(rounding, nominal, r_band, n_band):
    if not n_band[1]:
        if not r_band[1]:
            status, reason = "ALL", "ZERO_NOMINAL_AND_ROUNDING"
        elif r_band[0] > 0:
            status, reason = "NONE", "ZERO_NOMINAL_WITH_ROUNDING"
        else:
            status, reason = "UNKNOWN", "ZERO_NOMINAL_ROUNDING_UNCERTAIN"
        return dict(
            status=status, reason=reason, rate_bp=None, interval_bp=None,
            distance_from_3_bp=None, distance_interval_bp=None,
        )

    rate = 10_000 * rounding / nominal if nominal else None
    low = 10_000 * r_band[0] / n_band[1]
    if not r_band[1]:
        high = Fraction(0)
    else:
        high = 10_000 * r_band[1] / n_band[0] if n_band[0] else None
    return dict(
        status="POINT" if n_band[0] > 0 else "UNKNOWN",
        reason=None if n_band[0] else "NOMINAL_BELOW_PRINTED_RESOLUTION",
        rate_bp=_show(rate),
        interval_bp=_outward(low, high),
        distance_from_3_bp=_show(rate - FEE_BP if rate is not None else None),
        distance_interval_bp=_outward(low - FEE_BP, high - FEE_BP if high is not None else None),
    )


def cash(b, name):
    """Масштабировать широкую группу на 100 000 USD входящего NAV"""
    feed.require(isinstance(b, feed.Book) and name in feed.SCOPES, "Книга или фаза")
    scope = b.scopes[name]
    mean = {key: Fraction(value) for key, value in scope.mean.items()}

    # Нулевой счетчик задает точный ноль только для соответствующей статьи
    zeros = set()
    if scope.counts["missing"] == 0:
        zeros.add("missing")
    if scope.counts["positive"] == 0:
        zeros.update(("nominal", "commission"))
        if scope.counts["zero"] == 0:
            zeros.add("rounding")
    for key in zeros:
        feed.require(0 <= mean[key] <= CENT, "Нулевая статья")
        mean[key] = Fraction(0)
    bounds = {
        key: (Fraction(0), Fraction(0)) if key in zeros else _band(value, CENT)
        for key, value in mean.items()
    }

    nav = mean["nav"]
    feed.require(bounds["nav"][0] > 0, "Входящий NAV")
    scale = CAPITAL / nav
    cash_before = nav - mean["assigned"]
    component_change = mean["rounding"] - mean["commission"]
    reserve = mean["reserve"]
    pct_cash, pct_reserve = (Fraction(scope.pct[key]) for key in ("cash_of_nav", "reserve_of_nav"))
    pct_scale = Fraction(CAPITAL, 100)
    pct_before = tuple(pct_scale * x for x in _band(pct_cash, PP))
    pct_after = tuple(pct_scale * x for x in _band(pct_reserve, PP))

    _common(
        bounds["assigned"],
        _add(bounds["missing"], bounds["rounding"], bounds["nominal"]),
        "Состав назначений",
    )
    _common(bounds["commission"], tuple(FEE * n for n in bounds["nominal"]), "Тариф комиссии")
    assigned_band = _ratio(bounds["assigned"], bounds["nav"], CAPITAL)
    _common(_diff((CAPITAL, CAPITAL), assigned_band), pct_before, "Касса и NAV")
    _common(_ratio(bounds["reserve"], bounds["nav"], CAPITAL), pct_after, "Резерв и NAV")

    direct = _diff(
        _ratio(_add(bounds["reserve"], bounds["assigned"]), bounds["nav"], CAPITAL),
        (CAPITAL, CAPITAL),
    )
    components = _ratio(_diff(bounds["rounding"], bounds["commission"]), bounds["nav"], CAPITAL)
    pct_change = _diff(pct_after, pct_before)
    common = _common(_common(direct, components, "Денежное равенство"), pct_change, "Доли NAV")
    mean_change = (reserve - cash_before) * scale
    pct_center = (pct_reserve - pct_cash) * pct_scale
    missing_band = _ratio(bounds["missing"], bounds["nav"], CAPITAL)
    wrong_change = _add(common, missing_band)

    return dict(
        n=scope.n,
        central_values="APPROXIMATE_FROM_PUBLISHED_AGGREGATES",
        assigned_usd=_show(mean["assigned"] * scale),
        cash_usd=_show(cash_before * scale),
        missing_usd=_show(mean["missing"] * scale),
        rounding_usd=_show(mean["rounding"] * scale),
        nominal_usd=_show(mean["nominal"] * scale),
        fee_usd=_show(mean["commission"] * scale),
        reserve_usd=_show(reserve * scale),
        before_fee_reserve_usd=_show((cash_before + mean["rounding"]) * scale),
        reserve_from_components_usd=_show((cash_before + component_change) * scale),
        assigned_identity_residual_usd=_show(
            (mean["assigned"] - mean["missing"] - mean["rounding"] - mean["nominal"]) * scale
        ),
        reserve_identity_residual_usd=_show(mean_change - component_change * scale),
        change=dict(
            from_means_usd=_show(mean_change),
            from_nav_percent_usd=_show(pct_center),
            from_rounding_minus_fee_usd=_show(component_change * scale),
            estimates_diff_usd=_show(mean_change - pct_center),
            mean_interval_usd=_outward(*direct),
            nav_percent_interval_usd=_outward(*pct_change),
            component_interval_usd=_outward(*components),
            interval_usd=_outward(*common),
            direction=_direction(common),
        ),
        break_even=_threshold(mean["rounding"], mean["nominal"], bounds["rounding"], bounds["nominal"]),
        unknown_as_free=dict(
            overstatement_usd=_show(mean["missing"] * scale),
            overstatement_interval_usd=_outward(*missing_band),
            false_reserve_usd=_show((reserve + mean["missing"]) * scale),
            false_change_usd=_show(mean_change + mean["missing"] * scale),
            false_change_interval_usd=_outward(*wrong_change),
            direction=_direction(wrong_change),
        ),
    )


def study():
    return dict(
        capital_usd=_show(CAPITAL),
        fee_bp=_show(FEE_BP),
        books={
            b.key: {name: cash(b, name) for name in feed.SCOPES}
            for b in feed.cases()
        },
    )
