"""Целочисленные интервалы неизменных целей при переоценке старого счета"""

from fractions import Fraction
from math import ceil, floor

from markowitz import MICRO_PER_CENT, N_CAP, U_CAP, target


def weight(code):
    return Fraction(*(N_CAP if code == "N" else U_CAP))


def _clipped(code, old, quantity):
    return code == "N" and quantity == old


def _own_band(residual, old, code, quantity):
    if code == "D":
        return 1, None
    alpha = weight(code)
    intercept = alpha * old
    mass = Fraction(residual, MICRO_PER_CENT) * alpha
    clipped = _clipped(code, old, quantity)
    lower = 1 if clipped else max(1, floor(mass / (quantity + 1 - intercept)) + 1)
    margin = quantity - intercept
    upper = floor(mass / margin) if margin > 0 else None
    return lower, upper


def _other_band(residual, moved_old, old, code, mark, quantity):
    if code == "D" or moved_old == 0:
        return 1, None
    alpha = weight(code)
    intercept = alpha * Fraction(residual, MICRO_PER_CENT * mark)
    slope = alpha * Fraction(moved_old, mark)
    lower = max(1, ceil((quantity - intercept) / slope))
    upper = None if _clipped(code, old, quantity) else ceil((quantity + 1 - intercept) / slope) - 1
    return lower, upper


def unchanged_price_bands(nav, old, codes, marks, axis):
    """Два включенных диапазона цен в центах, сначала своей, затем другой цели"""
    quantities = target(nav, old, codes, marks)
    if type(axis) is not int or axis not in (0, 1):
        raise ValueError("STOP: требуется номер меняемой отметки 0 или 1")
    other = 1 - axis
    residual = nav - old[axis] * marks[axis] * MICRO_PER_CENT
    return (
        _own_band(residual, old[axis], codes[axis], quantities[axis]),
        _other_band(residual, old[axis], old[other], codes[other], marks[other], quantities[other]),
    )


def intersection(first, second):
    finite_upper = [value for value in (first[1], second[1]) if value is not None]
    return max(first[0], second[0]), min(finite_upper) if finite_upper else None


def next_claim(nav, old, codes, marks, axis):
    """Точное добавочное требование в миллионных USD для следующей целевой акции"""
    quantities = target(nav, old, codes, marks)
    if type(axis) is not int or axis not in (0, 1):
        raise ValueError("STOP: требуется номер бумаги 0 или 1")
    code = codes[axis]
    quantity = quantities[axis]
    if code == "D" or _clipped(code, old[axis], quantity):
        return None
    needed = Fraction((quantity + 1) * marks[axis] * MICRO_PER_CENT) / weight(code)
    return needed - nav


def neutral_hold_claim(nav, old, codes, marks, axis):
    """Минимальное добавочное требование для сохранения прежнего количества N"""
    target(nav, old, codes, marks)
    if type(axis) is not int or axis not in (0, 1):
        raise ValueError("STOP: требуется номер бумаги 0 или 1")
    if codes[axis] != "N":
        raise ValueError("STOP: граница удержания рассчитана для кода N")
    needed = Fraction(old[axis] * marks[axis] * MICRO_PER_CENT) / Fraction(*N_CAP)
    return max(Fraction(0), needed - nav)
