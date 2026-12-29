"""Точные границы разности оборота при ошибке базы до партии"""

from dataclasses import dataclass
from fractions import Fraction
from math import isqrt


ZERO = Fraction(0)
TURNOVER_LIMIT = Fraction(1, 4)
DRAWDOWN_LIMIT = Fraction(1, 20)
RADII = (ZERO, Fraction(1, 100), Fraction(1, 20), Fraction(1, 10), Fraction(1, 4))


@dataclass(frozen=True)
class Interval:
    low: Fraction
    high: Fraction
    low_errors: tuple[Fraction, Fraction]
    high_errors: tuple[Fraction, Fraction]


@dataclass(frozen=True)
class Root:
    exact: Fraction | None
    low: Fraction
    high: Fraction
    gap: Fraction
    slope: Fraction
    quadratic: Fraction
    discriminant: Fraction


@dataclass(frozen=True)
class Threshold:
    kind: str
    reason: str
    root: Root | None = None


def zero_root() -> Root:
    return Root(ZERO, ZERO, ZERO, ZERO, ZERO, ZERO, ZERO)


def first_root(gap: Fraction, slope: Fraction, quadratic: Fraction) -> Root:
    """Меньший положительный корень quadratic*e² - slope*e + gap"""
    discriminant = slope * slope - 4 * quadratic * gap
    if gap <= 0 or slope <= 0 or discriminant < 0:
        raise ValueError("нет условий для формулы первого корня")
    sqrt_num, sqrt_den = isqrt(discriminant.numerator), isqrt(discriminant.denominator)
    if sqrt_num ** 2 == discriminant.numerator and sqrt_den ** 2 == discriminant.denominator:
        exact = 2 * gap / (slope + Fraction(sqrt_num, sqrt_den))
        return Root(exact, exact, exact, gap, slope, quadratic, discriminant)

    # Ширина образа ограждения корня из дискриминанта не больше 2 gap / (scale slope²)
    display_scale = 10**12
    required = 2 * gap * display_scale / (slope * slope)
    scale = max(display_scale, required.numerator // required.denominator + 1)
    below = isqrt(discriminant.numerator * scale * scale // discriminant.denominator)
    sqrt_low, sqrt_high = Fraction(below, scale), Fraction(below + 1, scale)
    low = 2 * gap * display_scale / (slope + sqrt_high)
    high = 2 * gap * display_scale / (slope + sqrt_low)
    low = Fraction(low.numerator // low.denominator, display_scale)
    high = Fraction(-(-high.numerator // high.denominator), display_scale)
    return Root(None, low, high, gap, slope, quadratic, discriminant)


@dataclass(frozen=True)
class Difference:
    fixed: Fraction
    left: Fraction
    right: Fraction

    def __post_init__(self):
        if self.left < 0 or self.right < 0:
            raise ValueError("недоказанная доля оборота должна быть неотрицательной")

    @property
    def proxy(self) -> Fraction:
        return self.fixed + self.left - self.right

    def band(self, e: Fraction, *, common=False) -> Interval:
        if not 0 <= e < 1:
            raise ValueError("ошибка должна лежать в [0,1)")
        if common:
            delta = self.left - self.right
            shift = e if delta > 0 else -e if delta < 0 else ZERO
            low_errors, high_errors = (shift, shift), (-shift, -shift)
        else:
            low_errors, high_errors = (e, -e), (-e, e)
        return Interval(self.at(*low_errors), self.at(*high_errors), low_errors, high_errors)

    def at(self, left_error: Fraction, right_error: Fraction) -> Fraction:
        return self.fixed + self.left / (1 + left_error) - self.right / (1 + right_error)

    def effective(self, common: bool) -> tuple[Fraction, Fraction]:
        if not common:
            return self.left, self.right
        delta = self.left - self.right
        return max(ZERO, delta), max(ZERO, -delta)

    def limits_at_one(self, *, common=False) -> tuple[Fraction | None, Fraction | None]:
        left, right = self.effective(common)
        return (None if right else self.fixed + left / 2, None if left else self.fixed - right / 2)

    def possible(self, *, common=False, limit=TURNOVER_LIMIT) -> Threshold:
        gap = self.proxy - limit
        if gap <= 0:
            return Threshold("CLOSED_FROM", "порог выполнен при нулевой ошибке", zero_root())
        left, right = self.effective(common)
        low_at_one, _ = self.limits_at_one(common=common)
        if low_at_one is not None and low_at_one >= limit:
            kind = "TOUCH_AT_OPEN_ONE" if low_at_one == limit else "NONE"
            return Threshold(kind, "нижняя граница достигает порога только при исключенной ошибке 1"
                             if kind == "TOUCH_AT_OPEN_ONE" else "нижняя граница остается выше порога")
        return Threshold("CLOSED_FROM", "нижняя граница равна порогу",
                         first_root(gap, left + right, limit - self.fixed))

    def guarantee(self, *, common=False, limit=TURNOVER_LIMIT) -> Threshold:
        gap = limit - self.proxy
        if gap < 0:
            return Threshold("NONE", "порог нарушен при нулевой ошибке")
        left, right = self.effective(common)
        _, high_at_one = self.limits_at_one(common=common)
        if high_at_one is not None and high_at_one <= limit:
            return Threshold("OPEN_AT_ONE", "верхняя граница не превышает порог на всей области")
        if gap == 0:
            return Threshold("CLOSED_THROUGH", "порог гарантирован только при нулевой ошибке", zero_root())
        return Threshold("CLOSED_THROUGH", "верхняя граница равна порогу",
                         first_root(gap, left + right, self.fixed - limit))
