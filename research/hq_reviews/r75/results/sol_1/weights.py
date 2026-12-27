"""Точные границы долей при неизменных количествах"""

from fractions import Fraction as F
from math import ceil, floor


ISSUE_CAP = F(1, 10)
STOCK_CAP = F(4, 5)


def decompose(value0, nav0, value1, nav1):
    weight0, weight1 = F(value0, nav0), F(value1, nav1)
    return {
        "weight_before": weight0,
        "weight_after": weight1,
        "price_effect": F(value1 - value0, nav0),
        "denominator_effect": value1 * (F(1, nav1) - F(1, nav0)),
        "weight_change": weight1 - weight0,
    }


def crossing(cap, p0, own_fixed, own_shares, rest_fixed, rest_shares):
    """Граница строгого превышения при изменении одной котировки или общей цены группы"""
    margin_fixed = (1 - cap) * own_fixed - cap * rest_fixed
    slope = (1 - cap) * own_shares - cap * rest_shares
    root = -margin_fixed / slope
    first, last = (floor(root) + 1, floor(root)) if slope > 0 else (ceil(root) - 1, ceil(root))

    def values(price):
        equity = own_fixed + own_shares * price
        return equity, equity + rest_fixed + rest_shares * price

    start_equity, start_nav = values(p0)
    last_equity, last_nav = values(last)
    first_equity, first_nav = values(first)
    return {
        "cap": cap,
        "start_cents": p0,
        "root_cents": root,
        "root_shift_bp": F(10_000 * (root - p0), p0),
        "last_pass_cents": last,
        "first_breach_cents": first,
        "first_shift_bp": F(10_000 * (first - p0), p0),
        "last_weight": F(last_equity, last_nav),
        "nav_before_cents": start_nav,
        "nav_at_breach_cents": first_nav,
        **decompose(start_equity, start_nav, first_equity, first_nav),
    }


def crossing_examples():
    return {
        "issue_other_quotes": crossing(ISSUE_CAP, 1_000, 10_000, 0, 22_000, 70),
        "issue_own_quote": crossing(ISSUE_CAP, 1_000, 0, 10, 92_000, 0),
        "all_stock_common_quote": crossing(STOCK_CAP, 790, 0, 100, 20_000, 0),
    }


def rounding_effect(shares, before, after, money, group, cap):
    rounded = tuple(round(price) for price in after)
    rounded_before = tuple(round(price) for price in before)
    errors = tuple(price - exact for price, exact in zip(rounded, after, strict=True))

    def value_and_nav(prices):
        values = tuple(q * price for q, price in zip(shares, prices, strict=True))
        return sum(values[i] for i in group), money + sum(values)

    value0, nav0 = value_and_nav(before)
    value1, nav1 = value_and_nav(after)
    rounded_value0, rounded_nav0 = value_and_nav(rounded_before)
    rounded_value, rounded_nav = value_and_nav(rounded)
    raw = decompose(value0, nav0, value1, nav1)
    rounding = decompose(value1, nav1, rounded_value, rounded_nav)
    error0 = F(rounded_value0, rounded_nav0) - raw["weight_before"]
    group_shares = sum(shares[i] for i in group)
    bound = ((1 - cap) * group_shares + cap * (sum(shares) - group_shares)) / 2
    margin = value1 - cap * nav1
    rounded_margin = rounded_value - cap * rounded_nav
    return {
        "cap": cap, "shares": shares, "group": group, "money_cents": money,
        "before_cents": before, "after_cents": after, "rounded_cents": rounded, "errors_cents": errors,
        "nav_exact_cents": nav1, "nav_rounded_cents": rounded_nav,
        "raw": raw, "rounding": rounding, "initial_rounding_effect": error0,
        "rounded_weight_change": F(rounded_value, rounded_nav) - F(rounded_value0, rounded_nav0),
        "raw_margin_cents": margin, "rounded_margin_cents": rounded_margin, "margin_error_bound_cents": bound,
        "raw_breach": margin > 0, "rounded_breach": rounded_margin > 0,
        "breach_guaranteed": margin - bound > 0,
        "compliance_guaranteed": margin + bound <= 0,
    }


def rounding_examples():
    return {
        (case, name): rounding_effect((10,) * 8, (1_000,) * 8, (price,) * 8, 21_995, group, cap)
        for case, price in (("near", F(5_498, 5)), ("clear", F(5_527, 5)))
        for name, group, cap in (("issue", (0,), ISSUE_CAP), ("stock", tuple(range(8)), STOCK_CAP))
    }
