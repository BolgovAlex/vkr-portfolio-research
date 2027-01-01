"""Порог смены порядка капиталов на опубликованных счетах R133"""

from decimal import Decimal, DecimalException, localcontext
from itertools import combinations

from r190 import feed

HORIZONS = {"STRICT": (270, "2019-06-28"), "FLAT": (300, "2021-12-31")}


def _require(condition, key):
    if not condition:
        raise ValueError(f"STOP {key}")


def _amount(row, key):
    value = row.get(key)
    if type(value) is int:
        return Decimal(value)
    _require(isinstance(value, Decimal) and value.is_finite(), key)
    return value


def _account(rows):
    book = rows["STRICT"]["book"]
    _require(isinstance(book, str) and bool(book), "book")
    points = {}
    for scope, (months, end) in HORIZONS.items():
        row = rows[scope]
        _require(row["scope"] == scope and row["book"] == book, "scope")
        _require(type(row["months"]) is int and (row["months"], row["end"]) == (months, end), "horizon")
        nav, fee = _amount(row, "nav_usd"), _amount(row, "fees_usd")
        _require(nav > 0, "nav_usd")
        _require(fee >= 0, "fees_usd")
        points[scope] = (nav, fee)
    _require(points["FLAT"][1] >= points["STRICT"][1], "cumulative fees_usd")
    return book, points["STRICT"], points["FLAT"]


def _order(left, right):
    if left == right:
        return "TIE"
    return "LEFT" if left > right else "RIGHT"


def _jsonable(value):
    if isinstance(value, Decimal):
        decimals = max(8, -value.as_tuple().exponent)
        return format(value.copy_abs() if value == 0 else value, f".{decimals}f")
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    return value


def _crossover(left, right):
    a, (ls, ls_fee), (lf, lf_fee) = _account(left)
    b, (rs, rs_fee), (rf, rf_fee) = _account(right)
    _require(a != b, "book")

    strict_gap, flat_gap = ls - rs, lf - rf
    strict_fee_gap, flat_fee_gap = ls_fee - rs_fee, lf_fee - rf_fee
    strict_order, flat_order = _order(ls, rs), _order(lf, rf)
    reversal_op = {"LEFT": "<", "RIGHT": ">", "TIE": None}[strict_order]

    months = HORIZONS["FLAT"][0] - HORIZONS["STRICT"][0]
    tie = rs / ls
    observed_num, observed_den = lf * rs, rf * ls
    observed = observed_num / observed_den
    return {
        "pair": f"{a}-{b}",
        "continuation_months": months,
        "strict_gap_usd": strict_gap,
        "continuation_gap_usd": flat_gap - strict_gap,
        "flat_gap_usd": flat_gap,
        "strict_share_of_flat_gap_pct": strict_gap * 100 / flat_gap if flat_gap else None,
        "left_factor": lf / ls,
        "right_factor": rf / rs,
        "tie_ratio": tie,
        "tie_ratio_exact": {"numerator_usd": rs, "denominator_usd": ls},
        "tie_excess_pct": -strict_gap * 100 / ls,
        "tie_monthly_log_bp": tie.ln() * 10_000 / months,
        "observed_ratio": observed,
        "observed_excess_pct": (observed_num - observed_den) * 100 / observed_den,
        "observed_monthly_log_bp": observed.ln() * 10_000 / months,
        "relative_buffer_pct": flat_gap * 100 / rf,
        "strict_order": strict_order,
        "flat_order": flat_order,
        "reversal_op": reversal_op,
        "reversed": "TIE" not in (strict_order, flat_order) and strict_order != flat_order,
        "strict_fee_gap_usd": strict_fee_gap,
        "flat_fee_gap_usd": flat_fee_gap,
        "fee_gap_usd": flat_fee_gap - strict_fee_gap,
    }


def crossover(left, right):
    """Сравнить два счета на общих горизонтах и дать точный порог ничьей"""
    try:
        with localcontext() as ctx:
            ctx.prec = 60
            return _jsonable(_crossover(left, right))
    except (AttributeError, KeyError, TypeError, DecimalException):
        raise ValueError("STOP account") from None


def study():
    """Применить сравнение к шести парам в порядке H, B, M, E"""
    accounts = feed.accounts()
    _require(set(accounts) == set(feed.BOOKS), "books")
    pairs = [crossover(accounts[a], accounts[b]) for a, b in combinations(feed.BOOKS, 2)]
    closest = min(pairs, key=lambda row: Decimal(row["relative_buffer_pct"]).copy_abs())
    return {
        "pairs": pairs,
        "reversal_count": sum(row["reversed"] for row in pairs),
        "closest_to_tie_pair": closest["pair"],
    }
