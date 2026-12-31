"""Сертификат максимума F без повторения итераций расчета пакета"""

from fractions import Fraction as R
from math import inf, nextafter

from r137 import feed

CAP = R(1, 10)
LIMIT = R(4, 5)
FEE, SHIFT = R(str(feed.FEE)), R(str(feed.SHIFT))
BUY = (1 + SHIFT) * (1 + FEE) - 1
SELL = 1 - (1 - SHIFT) * (1 - FEE)


def outward(x, direction):
    """Перейти к соседнему float только при округлении внутрь интервала"""
    value = float(x)
    if direction * (R(value) - x) < 0:
        value = nextafter(value, direction * inf)
    return value


class Problem:
    """Доли из сигнала считаются точными двоичными числами, тариф задан десятичной ставкой"""

    def __init__(self, s, name, mode):
        self.c = tuple(map(R, s["c"]))
        self.w = tuple(map(R, s["targets"][name]))
        e = R(s["e"])
        if (mode not in feed.MODES or len(self.c) != len(self.w) or
                min(e, *self.c, *self.w, R(0)) < 0):
            raise ValueError("INPUT")
        self.q = sum(self.c, e)
        self.delayed = mode == "delayed"
        self.cash = max(R(0), 1 - self.q)
        self.lip = max(LIMIT, len(self.c) * CAP)
        self.k = (BUY + SELL) * self.lip
        if self.q > 1 + R(feed.TOL) or self.k >= 1 or BUY*LIMIT + SELL*self.q > 1:
            raise ValueError("DOMAIN")

    def ceiling(self, capital):
        ceiling = CAP * capital
        limits = tuple(min(x, ceiling) for x in self.w)
        h = sum((min(v, cap) for v, cap in zip(self.c, limits, strict=True)), R(0))
        f = min(sum(limits, R(0)), LIMIT * capital)
        if self.delayed:
            f = min(f, h + self.cash / (1 + BUY))
        return f, h

    def bounds(self, plan):
        a = R(plan["A"])
        if not 0 <= a <= 1:
            raise ValueError("CAPITAL")
        f, h = self.ceiling(a)
        kept = min(f, h)
        updated = 1 - BUY*(f-kept) - SELL*(self.q-kept)
        residual = abs(updated-a)
        radius = self.lip * residual / (1 - self.k)
        # Интервал охватывает также готовый пакет с машинным округлением
        observed = R(plan["F"])
        lo = min(observed, max(R(0), f - radius))
        hi = max(observed, min(LIMIT, sum(self.w, R(0)), f + radius))
        return dict(lower=outward(lo, -1), upper=outward(hi, 1),
                    residual=outward(residual, 1))


def certificate(s, name, mode):
    return Problem(s, name, mode).bounds(s["plans"][name, mode]["retain"])
