"""Доля управляемого счета при одной функции роста и двух ограничениях риска"""

from fractions import Fraction as Q
from math import fsum, log1p
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r155 import feed as previous
from r155.feed import BOOKS, LIMIT, ORIGINS, require
from r155.results.sol_1.api import quantiles

ZERO = Q(0)
ONE = Q(1)
BITS = 48
CENTS = 10_000_000


def cap(var):
    """Наибольшая доля при нулевой внешней доходности"""
    return ONE if var <= LIMIT else LIMIT / var


def sign_at(diff, den, z):
    """Знак суммы производных через целые границы, при касании точная сумма"""
    require(ZERO <= z <= ONE and len(diff) > 0 and den > 0, "Точка")
    num, d = z.numerator, z.denominator
    scale = 1 << 80
    # Общий положительный множитель d для всех слагаемых
    lower = 0
    for v in diff:
        base = den * d + v * num
        require(base > 0, "Капитал")
        lower += (v * scale) // base
    if lower > 0:
        return 1
    if lower + len(diff) <= 0:
        return -1
    exact = sum((Q(v, den * d + v * num) for v in diff), ZERO)
    return int(exact > 0) - int(exact < 0)


def optimum(diff, den):
    """Скобка для непрерывного максимума, при полном равенстве выбрать ноль"""
    if sign_at(diff, den, ZERO) <= 0:
        return ZERO, ZERO
    if sign_at(diff, den, ONE) >= 0:
        return ONE, ONE
    low, high = ZERO, ONE
    for _ in range(BITS):
        mid = (low + high) / 2
        s = sign_at(diff, den, mid)
        if s == 0:
            return mid, mid
        if s > 0:
            low = mid
        else:
            high = mid
    return low, high


def expected(diff, den, z):
    return fsum(log1p(float(z * Q(v, den))) for v in diff) / len(diff)


def size(row, q_max):
    den = row["den"]
    diff = tuple(
        a * b - den
        for a, b in zip(sorted(row["x"]), sorted(row["y"], reverse=True), strict=True)
    )
    require(
        len(diff) == previous.PAIRS and min(diff) > -den and row["q_ind"] <= q_max,
        "Сценарии",
    )
    lo, hi = optimum(diff, den)
    u = cap(row["q_ind"])
    v = cap(q_max)
    changed = v < u and sign_at(diff, den, v) > 0
    # Внутренние значения для оценки берем по безопасной нижней границе
    independent = min(lo, u)
    protected = min(lo, v)
    require(
        hi - lo <= Q(1, 1 << BITS) and ZERO <= protected <= independent <= ONE, "Доля"
    )
    require(
        (independent > protected) == changed
        and (independent * q_max > LIMIT) == changed,
        "Не различены близкие решения",
    )
    require(
        independent * row["q_ind"] <= LIMIT and protected * q_max <= LIMIT,
        "Порог риска",
    )
    return dict(
        **row,
        diff=diff,
        q_max=q_max,
        lo=lo,
        hi=hi,
        cap_i=u,
        cap_r=v,
        z_i=independent,
        z_r=protected,
        changed=changed,
    )


def decisions(rows):
    worst = quantiles(rows)["high"]
    return tuple(size(row, q) for row, q in zip(rows, worst, strict=True))


def panel(root, *, evaluate=False):
    past = previous.panel(root)
    plans = {k: decisions(past[k]) for k in BOOKS}
    if not evaluate:
        return plans
    archive, outcomes = previous.panel(root, evaluate=True)
    require(archive == past, "Входы до исходов")
    return plans, outcomes
