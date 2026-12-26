"""Целые изменения при фиксированных остатках, целях и лимитах"""
from dataclasses import dataclass
from fractions import Fraction as Q
from math import floor

FEE = Q(3, 10000)


def require(ok, label):
    if not ok:
        raise ValueError(f"STOP {label}")


@dataclass(frozen=True)
class Request:
    held: int
    target: int
    limit_cents: int

    def __post_init__(self):
        require(all(type(v) is int and v >= 0 for v in (self.held, self.target, self.limit_cents))
                and (self.held == self.target or self.limit_cents > 0), "fixed request")

    @property
    def change(self):
        return self.target-self.held

    @property
    def unit(self):
        return Q(self.limit_cents, 100)*(1+FEE)


@dataclass(frozen=True)
class Cell:
    lower: Q
    upper: Q | None

    def contains(self, cash):
        return cash >= self.lower and (self.upper is None or cash < self.upper)


def reserve(requests, quantities):
    return sum((max(quantities[k], 0)*r.unit for k, r in requests.items()), Q(0))


class Staircase:
    def __init__(self, requests):
        self.lines = dict(requests)
        self.full = reserve(self.lines, {k: r.change for k, r in self.lines.items()})

    def package(self, available):
        # Вход - только доступные до покупок деньги, без выручки текущих продаж
        require(isinstance(available, (int, Q)) and available >= 0, "available cash")
        scale = min(Q(1), Q(available)/self.full) if self.full else Q(1)
        return {k: floor(scale*r.change) if r.change > 0 else r.change
                for k, r in self.lines.items()}

    def cell(self, available):
        quantities = self.package(available)
        lower, upper = Q(0), None
        for k, r in self.lines.items():
            n = r.change
            if n > 0:
                q = quantities[k]
                lower = max(lower, self.full*q/n)
                if q < n:
                    bound = self.full*(q+1)/n
                    upper = bound if upper is None else min(upper, bound)
        return Cell(lower, upper)

    def equivalent(self, left, right):
        require(isinstance(right, (int, Q)) and right >= 0, "available cash")
        return self.cell(left).contains(right)
