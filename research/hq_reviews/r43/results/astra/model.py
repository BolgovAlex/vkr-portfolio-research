"""Доказательства на общем векторе глубин без изменения пакета"""
from dataclasses import dataclass
from fractions import Fraction as Q
from itertools import permutations
from math import ceil, floor

BOOKS = "HBM"
RANKINGS = tuple(sorted("".join(p) for p in permutations(BOOKS)))
PAIRS = ("B-H", "B-M", "H-M")


def require(ok, label):
    if not ok:
        raise ValueError(f"STOP {label}")


def decimal(q, places=12, rounding=None):
    value = Q(q) * 10**places
    if rounding is None:
        require(value.denominator == 1, "decimal places")
        n = value.numerator
    else:
        n = rounding(value)
    whole, part = divmod(abs(n), 10**places)
    return (("-" if n < 0 else "") + f"{whole}.{part:0{places}d}").rstrip("0").rstrip(".")


@dataclass(frozen=True)
class Book:
    cap: Q
    floor80: Q
    floor10: Q

    def slacks(self, loss):
        spare = self.cap-loss
        return spare, self.floor80 + spare*Q(4, 5), self.floor10 + spare/10


def feasible(books, losses, models=BOOKS):
    return all(losses[m] >= 0 and min(books[m].slacks(losses[m])) >= 0 for m in models)


def totals(grid, depths):
    require(depths.keys() == grid.keys(), "incomplete vector")
    result = dict.fromkeys(BOOKS, Q(0))
    for k, d in depths.items():
        require(type(d) is int and d in grid[k], "depth")
        for m in BOOKS:
            result[m] += grid[k][d][m]
    return result


def higher(a, b):
    return a is not None and b is not None and a[0] > b[1]


def strict_order(bands):
    for order in RANKINGS:
        first, middle, last = (bands[m] for m in order)
        if higher(first, middle) and higher(middle, last):
            return order
    return None


def interval(proof, a, b, left, right):
    require(higher(left, right), "strict sign")
    low = decimal(left[0]-right[1], 40, floor)
    high = decimal(left[1]-right[0], 40, ceil)
    require(Q(low) > 0, "display precision")
    return dict(proof_id=proof, higher=a, lower=b, product_gap_min=low, product_gap_max=high, sign="POS")


class Experiment:
    def __init__(self, grid, books, band):
        self.grid = grid
        self.books = books
        self.band = band
        self.full = {k: max(group) for k, group in grid.items()}
        self.found = {}
        self.blocked = {}

    def try_vector(self, depths):
        losses = totals(self.grid, depths)
        if not feasible(self.books, losses):
            return None
        bounds = {m: self.band(m, losses[m]) for m in BOOKS}
        order = strict_order(bounds)
        if order:
            require(order not in self.blocked, "contradictory certificate")
            self.found.setdefault(order, (dict(depths), losses, bounds))
        return order

    def exclude(self, a, b):
        # Если a выше b даже при максимальном ущербе a и нулевом b, b выше a невозможно
        worst = self.band(a, self.books[a].cap)
        best = self.band(b, Q(0))
        if not higher(worst, best):
            return
        for order in RANKINGS:
            if order.index(b) < order.index(a):
                require(order not in self.found, "contradictory certificate")
                self.blocked.setdefault(order, (a, b, worst, best))

    def pending(self):
        return set(RANKINGS) - self.found.keys() - self.blocked.keys()

    def two_issues(self):
        # Для M на первом месте достаточно попробовать сдвиги только B и только H
        moves = {"B": [], "H": []}
        for k, group in self.grid.items():
            for d, loss in group.items():
                affected = [m for m in BOOKS if loss[m]]
                if len(affected) == 1 and affected[0] in moves and feasible(self.books, loss):
                    moves[affected[0]].append((k, d))
        checked = 0
        for k, d in moves["B"]:
            for j, t in moves["H"]:
                if not any(r.startswith("M") for r in self.pending()):
                    return checked
                if k[0] != j[0]:
                    self.try_vector({**self.full, k: d, j: t})
                    checked += 1
        return checked
