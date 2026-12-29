"""Ближайшие оценки на положительной целочисленной сетке цен."""

from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction as Q
from math import ceil, floor

METHODS = ("MEAN5", "MED5", "PEERS", "PREV")


@dataclass(frozen=True)
class Cell:
    kind: str
    names: tuple[str, ...]
    first: int | None
    last: int | None
    reason: str = ""
    middle: Q | None = None

    @property
    def state(self):
        if self.first is None:
            return "EMPTY"
        return "UNBOUNDED" if self.last is None else "FINITE"

    def contains(self, cent):
        return self.first is not None and self.first <= cent and (
            self.last is None or cent <= self.last)

    def closest(self, cent):
        if self.first is None:
            raise ValueError("empty cell")
        if cent < self.first:
            return self.first
        if self.last is not None and cent > self.last:
            return self.last
        return cent


@dataclass(frozen=True)
class Hit:
    cent: int
    winners: tuple[str, ...]


def cells(estimates):
    """Все классы ближайших оценок и разделяющие их точки, включая пустые."""
    if not estimates or not set(estimates) <= set(METHODS):
        raise ValueError("expected available methods only")
    groups = defaultdict(list)
    for name in sorted(estimates):
        x = estimates[name]
        if type(x) not in (int, Q) or x <= 0:
            raise ValueError("positive exact cents required")
        groups[Q(x)].append(name)
    values = sorted(groups)
    result = []
    first = 1
    for i, value in enumerate(values):
        names = tuple(groups[value])
        if i+1 == len(values):
            result.append(Cell("LEVEL", names, first, None))
            break
        right = values[i+1]
        mid = (value + right)/2
        last = ceil(mid) - 1
        if first <= last:
            result.append(Cell("LEVEL", names, first, last))
        else:
            result.append(Cell("LEVEL", names, None, None, "NO_POSITIVE_CENT"))
        tie = tuple(sorted(names + tuple(groups[right])))
        if mid.denominator == 1:
            result.append(Cell("MIDPOINT", tie, int(mid), int(mid), middle=mid))
        else:
            result.append(Cell("MIDPOINT", tie, None, None, "BETWEEN_CENTS", mid))
        first = floor(mid) + 1
    return tuple(result)


def partition(catalog):
    """В непустом разбиении нет дыр, перекрытий и искусственного конца."""
    regions = tuple(c for c in catalog if c.first is not None)
    if not regions or regions[0].first != 1 or regions[-1].last is not None:
        raise ValueError("uncovered tail")
    for left, right in zip(regions, regions[1:]):
        if left.last is None or left.last+1 != right.first:
            raise ValueError("non-consecutive cells")
    return regions


def winners(regions, cent):
    if type(cent) is not int or cent <= 0:
        raise ValueError("positive integer reference required")
    return next(c.names for c in regions if c.contains(cent))


def sensitivity(regions, candidate):
    """Ближайшие свидетели каждого условия, с сохранением обоих направлений."""
    old = winners(regions, candidate)
    tests = {
        "CHANGE": lambda c: c.names != old,
        "TIE": lambda c: len(c.names) > 1,
        "SHARE": lambda c: bool(set(old).intersection(c.names) and set(c.names).difference(old)),
        "MIDPOINT": lambda c: c.kind == "MIDPOINT",
        "STRICT": lambda c: set(old).isdisjoint(c.names),
        "NEW_SOLE": lambda c: len(c.names) == 1 and c.names[0] not in old,
    }
    answers = {}
    for kind, matches in tests.items():
        hits = [Hit(c.closest(candidate), c.names) for c in regions if matches(c)]
        distance = min((abs(h.cent-candidate) for h in hits), default=None)
        answers[kind] = tuple(h for h in hits if abs(h.cent-candidate) == distance)
    return old, answers
