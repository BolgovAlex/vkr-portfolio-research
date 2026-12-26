"""Рациональные аргументы логарифмов и сертификаты для непрерывных ставок"""

from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal, localcontext
from fractions import Fraction as Q

from account import Line, check

D = Q(201, 200)
PERIODS = ("jan", "feb", "mean")
TARGETS = {1: "+delta", 0: "0", -1: "-delta"}


def log_bp(ratio, divisor=1):
    with localcontext() as ctx:
        ctx.prec = 70
        return (Decimal(ratio.numerator) / Decimal(ratio.denominator)).ln() * 10000 / divisor


DELTA = log_bp(D, 12)


def text(value):
    return format(value, ".18f")


def sign(x):
    return (x > 0) - (x < 0)


@dataclass(frozen=True)
class Curve:
    xj: Line
    yj: Line
    xt: Line
    yt: Line

    @classmethod
    def from_books(cls, first, second, fixed_control=False):
        def control(f):
            return Line(f(10), 0) if fixed_control else f
        return cls(first.jan, control(second.jan), first.feb, control(second.feb))

    def ratios(self, b):
        j = Q(self.xj(b), self.yj(b))
        t = Q(self.xt(b), self.yt(b))
        return {"jan": j, "feb": t / j, "mean": t}

    def values(self, b):
        return {key: log_bp(r, 2 if key == "mean" else 1) for key, r in self.ratios(b).items()}

    def comparable(self, period, b):
        # Экспонента эффекта, деленного на 5000, без вычисления логарифмов
        return self.ratios(b)[period] ** (1 if period == "mean" else 2)

    def side(self, period, b, target):
        return sign(self.comparable(period, b) ** 6 - D ** target)

    def derivative(self, period, left, right):
        """Коэффициенты в базисе Бернштейна для числителя производной"""
        kj = self.xj.a * self.yj.u - self.yj.a * self.xj.u
        kt = self.xt.a * self.yt.u - self.yt.a * self.xt.u

        def numerator(b):
            if period == "mean":
                return kt
            if period == "jan":
                return kj
            return kt * self.xj(b) * self.yj(b) - kj * self.xt(b) * self.yt(b)

        a, c = numerator(left), numerator(right)
        mid = numerator(Q(left + right, 2))
        coefficients = (a, 2 * mid - Q(a + c, 2), c)
        check(min(coefficients) > 0 or max(coefficients) < 0, "monotonicity")
        return coefficients

    def isolate(self, period, target, left, right):
        """На строго монотонном участке возвращаем точку или рациональный интервал"""
        start = self.side(period, left, target)
        end = self.side(period, right, target)
        if not start:
            return Q(left), Q(left)
        if not end:
            return Q(right), Q(right)
        if start == end:
            return None
        if target == 0 and period in ("jan", "mean"):
            x, y = (self.xj, self.yj) if period == "jan" else (self.xt, self.yt)
            fee = Q(x.a - y.a, x.u - y.u)
            return fee, fee
        scale = 10 ** 10
        lo, hi = left * scale, right * scale
        while hi - lo > 1:
            mid = (lo + hi) // 2
            direction = self.side(period, Q(mid, scale), target)
            if not direction:
                return Q(mid, scale), Q(mid, scale)
            if direction == start:
                lo = mid
            else:
                hi = mid
        return Q(lo, scale), Q(hi, scale)


def separate(curves) -> Iterator[dict]:
    """Проверка всех соседних кривых при общей ставке по точным границам"""
    def value(key, b):
        pair, period = key
        return curves[pair].comparable(period, b)

    def certify(upper, lower, l, r):
        top = min(value(upper, l), value(upper, r))
        bottom = max(value(lower, l), value(lower, r))
        if top > bottom:
            yield dict(pair=upper[0], period=upper[1], lower_pair=lower[0], lower_period=lower[1],
                       fee_bp=l, end_bp=r, min_upper_ratio=top, max_lower_ratio=bottom)
        else:
            check(r - l > Q(1, 10**9), "curve separation")
            mid = Q(l + r, 2)
            yield from certify(upper, lower, l, mid)
            yield from certify(upper, lower, mid, r)

    keys = [(p, h) for p in curves for h in PERIODS]
    keys.sort(key=lambda key: value(key, 0), reverse=True)
    for upper, lower in zip(keys, keys[1:]):
        yield from certify(upper, lower, 0, 50)
