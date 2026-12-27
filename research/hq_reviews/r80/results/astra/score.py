"""Точный CRPS и разность для одного общего исхода в долях доходности"""

from bisect import bisect_right
from dataclasses import dataclass
from fractions import Fraction as Q
from itertools import accumulate
from math import lcm

BP = 10000


def check(ok, key):
    if not ok:
        raise ValueError(f"STOP {key}")


@dataclass(frozen=True)
class Terms:
    distance: Q
    dispersion: Q

    @property
    def crps(self):
        return self.distance-self.dispersion

    def __sub__(self, other):
        return Terms(self.distance-other.distance, self.dispersion-other.dispersion)


class Empirical:
    """Общий целочисленный масштаб нужен только для ускорения точной арифметики"""

    def __init__(self, values):
        self.nodes = tuple(sorted(values))
        self.n = n = len(self.nodes)
        check(n and self.nodes[0] >= -1, "область прогнозов")
        self.scale = d = lcm(*(x.denominator for x in self.nodes))
        self.x = x = tuple(v.numerator*(d//v.denominator) for v in self.nodes)
        self.prefix = tuple(accumulate(x, initial=0))
        direct = sum(abs(a-b) for a in x for b in x)
        ordered = sum((2*j-n-1)*v for j, v in enumerate(x, 1))
        check(direct == 2*ordered, "парная часть CRPS")
        self.dispersion = Q(BP*ordered, n*n*d)

    def evaluate(self, y):
        check(y >= -1, "область исхода")
        z = y*self.scale
        k = bisect_right(self.x, z)
        ordered = (2*k-self.n)*z+self.prefix[-1]-2*self.prefix[k]
        a, b = z.numerator, z.denominator
        direct = sum(abs(v*b-a) for v in self.x)
        check(ordered == Q(direct, b), "расстояние до исхода")
        value = Terms(ordered*Q(BP, self.scale*self.n), self.dispersion)
        check(value.crps >= 0, "знак CRPS")
        return value


class Pair:
    def __init__(self, h, b):
        self.h, self.b = Empirical(h), Empirical(b)
        check(self.h.n == self.b.n, "длины прогнозов")

    def evaluate(self, y):
        h, b = self.h.evaluate(y), self.b.evaluate(y)
        return h, b, b-h

    def envelope(self, left):
        """Перебор концов линейных участков на [left, +inf), при равенстве первый"""
        nodes = sorted({left, *(v for law in (self.h, self.b) for v in law.nodes if v >= left)})
        points = [(y, self.evaluate(y)[2].crps) for y in nodes]
        check(self.evaluate(nodes[-1]+1)[2].crps == points[-1][1], "правый хвост")
        return (min(points, key=lambda p: p[1]), max(points, key=lambda p: p[1]), points)


def basket(row):
    check(len(row) == 16, "размер корзины")
    return sum(row, Q(0))/20


def basket_floor(outcomes):
    check(any(y is None for y in outcomes), "нет пропуска")
    return basket([Q(-1) if y is None else y for y in outcomes])


def complete(outcomes, target):
    """Достигающий набор для корзины. Избыток отдаем первому пропуску"""
    floor = basket_floor(outcomes)
    check(target >= floor, "недостижимый исход корзины")
    filled = [Q(-1) if y is None else y for y in outcomes]
    filled[outcomes.index(None)] += 20*(target-floor)
    check(basket(filled) == target, "свидетель корзины")
    return filled
