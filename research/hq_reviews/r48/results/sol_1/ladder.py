"""Точное разбиение непрерывной кассы для FLOOR и REMAINDER"""

from bisect import bisect_left
from dataclasses import dataclass, replace
from fractions import Fraction
from itertools import combinations
from math import ceil, floor


RULES = ("FLOOR", "REMAINDER")
BUY_MICRO_PER_CENT = 10_003


@dataclass(frozen=True)
class Part:
    low: Fraction
    high: Fraction
    low_included: bool
    high_included: bool
    vector: tuple[int, ...]


class Ladder:
    def __init__(self, orders):
        self.orders = tuple(sorted(orders))
        if not self.orders or len({sid for sid, _, _ in self.orders}) != len(self.orders):
            raise ValueError("Нужны уникальные строки покупок")
        if any(type(q) is not int or type(cents) is not int or min(q, cents) <= 0
               for _, q, cents in self.orders):
            raise ValueError("Количество и лимит должны быть положительными целыми")
        self.ids = tuple(sid for sid, _, _ in self.orders)
        self.q = tuple(q for _, q, _ in self.orders)
        self.costs = tuple(cents * BUY_MICRO_PER_CENT for _, _, cents in self.orders)
        self.full = self.reserve(self.q)

    def reserve(self, vector):
        return sum(qty * cost for qty, cost in zip(vector, self.costs, strict=True))

    def base(self, cash):
        return tuple(floor(cash * qty / self.full) for qty in self.q)

    def vector(self, cash, rule):
        cash = Fraction(cash)
        if cash < 0 or rule not in RULES:
            raise ValueError("STOP отрицательная касса или неизвестное правило")
        if cash >= self.full:
            return self.q
        base = self.base(cash)
        if rule == "FLOOR":
            return base
        fractions = tuple(cash * qty / self.full - count for qty, count in zip(self.q, base, strict=True))
        # Индексы уже упорядочены по security_id
        ranking = sorted(range(len(base)), key=lambda i: (-fractions[i], i))
        result = list(base)
        left = cash - self.reserve(base)
        for i in ranking:
            if self.costs[i] <= left:
                result[i] += 1
                left -= self.costs[i]
        return tuple(result)

    def critical(self, low, high, rule):
        points = {low, high}
        if low < self.full < high:
            points.add(Fraction(self.full))
        for qty in set(self.q):
            for count in range(1, qty):
                point = Fraction(count * self.full, qty)
                if low < point < high:
                    points.add(point)
        if rule == "FLOOR":
            return sorted(points)

        floors = sorted(points)
        pairs = [(i, j) for i, j in combinations(range(len(self.q)), 2) if self.q[i] != self.q[j]]
        for lo, hi in zip(floors, floors[1:]):
            if lo >= self.full:
                continue
            base = self.base((lo + hi) / 2)
            for i, j in pairs:
                point = Fraction(self.full * (base[i] - base[j]), self.q[i] - self.q[j])
                if lo < point < hi:
                    points.add(point)

        sums = {0}
        for cost in self.costs:
            sums |= {amount + cost for amount in sums}
        ranking_cells = sorted(points)
        for lo, hi in zip(ranking_cells, ranking_cells[1:]):
            if lo >= self.full:
                continue
            spent = self.reserve(self.base((lo + hi) / 2))
            points.update(Fraction(spent + threshold) for threshold in sums if lo < spent + threshold < hi)
        return sorted(points)

    def partition(self, low, high, rule):
        low, high = Fraction(low), Fraction(high)
        if not 0 <= low <= high or rule not in RULES:
            raise ValueError("Неверный диапазон кассы или правило")
        parts = []

        def append(lo, hi, included, at):
            vector = self.vector(at, rule)
            if parts and parts[-1].vector == vector:
                parts[-1] = replace(parts[-1], high=hi, high_included=included)
            else:
                parts.append(Part(lo, hi, included, included, vector))

        points = self.critical(low, high, rule)
        append(low, low, True, low)
        for left, right in zip(points, points[1:]):
            append(left, right, False, (left + right) / 2)
            append(right, right, True, right)
        return parts


class Lookup:
    def __init__(self, parts):
        self.parts = parts
        self.ends = [p.high for p in parts]

    def at(self, cash):
        i = bisect_left(self.ends, cash)
        while i < len(self.parts) and self.ends[i] == cash and not self.parts[i].high_included:
            i += 1
        if i >= len(self.parts):
            raise ValueError("Касса вне разбиения")
        part = self.parts[i]
        if cash < part.low or (cash == part.low and not part.low_included):
            raise ValueError("Касса вне разбиения")
        return part.vector


def leftover_extrema(ladder, parts):
    continuous = []
    discrete = []
    for part in parts:
        if part.low >= ladder.full:
            continue
        hi = min(part.high, ladder.full)
        included = part.high_included and hi < ladder.full
        reserve = ladder.reserve(part.vector)
        continuous.append((hi - reserve, included, hi, part))
        lo_int = ceil(part.low) if part.low_included else floor(part.low) + 1
        hi_int = floor(hi) if included else ceil(hi) - 1
        if lo_int <= hi_int:
            discrete.append((hi_int - reserve, hi_int, part))
    sup = max(continuous, key=lambda x: (x[0], x[1]), default=None)
    maximum_micro = max(discrete, key=lambda x: x[0], default=None)
    return sup, maximum_micro
