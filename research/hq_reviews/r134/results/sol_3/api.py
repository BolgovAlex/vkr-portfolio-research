"""Точная арифметика сокращения встречных распоряжений в USD"""

from dataclasses import dataclass
from decimal import Decimal, localcontext
from fractions import Fraction


ZERO = Fraction()
ONE = Fraction(1)
ABS_TOL = Fraction("1e-10")
REL_TOL = Fraction("1e-11")
PAIRS = (("H", "B", Fraction(1, 2)), ("M", "B", Fraction(9, 10)), ("H", "M", Fraction(1, 2)))


def fraction(value):
    if value is None:
        raise ValueError("MISSING_NUMBER")
    if isinstance(value, bool):
        raise ValueError("INVALID_NUMBER")
    try:
        return Fraction(str(value))
    except (ValueError, ZeroDivisionError, OverflowError):
        raise ValueError("INVALID_NUMBER") from None


def agrees(first, second, *, abs_tol=ABS_TOL, rel_tol=REL_TOL):
    return abs(first - second) <= max(abs_tol, rel_tol * max(abs(first), abs(second)))


@dataclass(frozen=True)
class Leg:
    keys: tuple
    nav: Fraction
    changes: tuple
    exits: Fraction
    pre_cash: Fraction
    post_cash: Fraction
    turnover_usd: Fraction
    fee_usd: Fraction
    turnover_error: Fraction
    fee_error: Fraction


def leg(keys, book, fee):
    """Сохраненный план на полном капитале одной политики"""
    keys = tuple(keys)
    if any(not isinstance(key, str) or not key for key in keys) or len(set(keys)) != len(keys):
        raise ValueError("INVALID_CURRENT_KEYS")
    if len(book["x"]) != len(keys) or len(book["c"]) != len(keys):
        raise ValueError("INVALID_PLAN_LENGTH")
    x = tuple(map(fraction, book["x"]))
    c = tuple(map(fraction, book["c"]))
    nav, exit_share = fraction(book["nav"]), fraction(book["e"])
    if nav <= 0 or min((*x, *c, exit_share, fee)) < 0:
        raise ValueError("INVALID_PLAN_VALUE")
    deltas = tuple(a - b for a, b in zip(x, c, strict=True))
    turnover = exit_share + sum(map(abs, deltas), ZERO)
    calc_fee = fee * turnover
    saved_turnover, saved_fee = fraction(book["turnover"]), fraction(book["fee"])
    if not agrees(turnover, saved_turnover):
        raise ValueError("SAVED_TURNOVER_MISMATCH")
    if not agrees(calc_fee, saved_fee):
        raise ValueError("SAVED_FEE_MISMATCH")
    pre = ONE - exit_share - sum(c, ZERO)
    post = ONE - sum(x, ZERO) - calc_fee
    if pre < 0 or post < 0:
        raise ValueError("INDIVIDUAL_CASH_NEGATIVE")
    return Leg(
        keys, nav, tuple(nav * v for v in deltas), nav * exit_share, nav * pre, nav * post,
        nav * turnover, nav * calc_fee, abs(turnover - saved_turnover), abs(calc_fee - saved_fee),
    )


@dataclass(frozen=True)
class Netting:
    deltas: tuple
    gross: Fraction
    net: Fraction
    crossed: Fraction
    crossed_keys: int
    exit_usd: Fraction
    commission_before: Fraction
    commission_after: Fraction
    saving: Fraction
    cash_before: Fraction
    cash_separate: Fraction
    cash_combined: Fraction


def netting(first, second, alpha, fee):
    """Сопоставляет одновременные распоряжения на одних текущих метках"""
    if first.keys != second.keys or not 0 <= alpha <= 1 or fee < 0:
        raise ValueError("INCOMPATIBLE_NETTING_INPUT")
    beta = ONE - alpha
    planned = tuple(zip(
        (alpha * v for v in first.changes), (beta * v for v in second.changes), strict=True,
    ))
    offsets = tuple(min(abs(a), abs(b)) for a, b in planned if a * b < 0)
    delta = tuple(a + b for a, b in planned)
    match = sum(offsets, ZERO)
    outside = alpha * first.exits + beta * second.exits
    gross = alpha * first.turnover_usd + beta * second.turnover_usd
    net = outside + sum(map(abs, delta), ZERO)
    before_fee = alpha * first.fee_usd + beta * second.fee_usd
    after_fee = fee * net
    saving = before_fee - after_fee
    cash_before = alpha * first.pre_cash + beta * second.pre_cash
    separate = alpha * first.post_cash + beta * second.post_cash
    combined = cash_before + outside - sum(delta, ZERO) - after_fee
    if gross - net != 2 * match or saving != 2 * fee * match or combined != separate + saving:
        raise ValueError("NETTING_IDENTITY_MISMATCH")
    if combined < 0:
        raise ValueError("COMBINED_CASH_NEGATIVE")
    return Netting(delta, gross, net, match, len(offsets), outside, before_fee, after_fee, saving,
                   cash_before, separate, combined)


def wealth(first, second, alpha, saving):
    """Конечный капитал и точный порог преимущества над лучшей полной частью"""
    if first <= 0 or second < 0 or not 0 < alpha < 1 or saving < 0:
        raise ValueError("INVALID_TERMINAL_WEALTH")
    separate = alpha * first + (ONE - alpha) * second
    combined = separate + saving
    best = max(first, second)
    needed = best - separate
    if combined < alpha * first:
        raise ValueError("LOWER_BOUND_VIOLATED")
    return dict(first=first, second=second, separate=separate, combined=combined, best=best,
                excess_over_best=combined - best, saving_to_tie_best=needed,
                floor_vs_first=alpha, floor_vs_best=min(alpha, ONE - alpha))


def annual_relative_bp(ratio, months):
    if ratio < 0 or type(months) is not int or months <= 0:
        raise ValueError("INVALID_ANNUALIZATION")
    with localcontext() as ctx:
        ctx.prec = 48
        scale = Decimal(ratio.numerator) / Decimal(ratio.denominator)
        return (scale ** (Decimal(12) / months) - 1) * 10_000
