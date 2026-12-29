"""Сравнение подтвержденных остатков по именам и целым количествам"""

from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction

from inputs import MODELS, Inventory, Start, Window


PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
ZERO = Fraction(0)


@dataclass(frozen=True)
class Move:
    security_id: str
    before: int
    after: int

    @property
    def kind(self) -> str:
        if self.before == 0:
            return "ENTRY"
        if self.after == 0:
            return "EXIT"
        if self.after > self.before:
            return "RETAINED_INCREASE"
        if self.after < self.before:
            return "RETAINED_DECREASE"
        return "RETAINED_UNCHANGED"


def moves(before: Inventory, after: Inventory) -> tuple[Move, ...]:
    return tuple(Move(security, before.get(security, 0), after.get(security, 0))
                 for security in sorted(before.keys() | after.keys())
                 if before.get(security, 0) > 0 or after.get(security, 0) > 0)


@dataclass(frozen=True)
class Overlap:
    left: frozenset[str]
    right: frozenset[str]

    @property
    def common(self) -> frozenset[str]:
        return self.left & self.right

    @property
    def union(self) -> frozenset[str]:
        return self.left | self.right

    @property
    def result(self) -> Fraction | None:
        common, union = self.common, self.union
        return Fraction(len(common), len(union)) if union else None

    @property
    def identical(self) -> bool:
        return bool(self.left) and self.left == self.right


def overlap(left: Inventory, right: Inventory) -> Overlap:
    return Overlap(frozenset(sid for sid, q in left.items() if q > 0), frozenset(sid for sid, q in right.items() if q > 0))


@dataclass(frozen=True)
class Run:
    start: int
    end: int

    @property
    def closes(self) -> int:
        return self.end - self.start + 1


def longest_run(sets: Sequence[frozenset[str] | None], offset: int, *, fixed: bool) -> Run | None:
    best = None
    first = None
    previous = None
    for i, current in enumerate(sets, offset):
        if current is None:
            first = None
        else:
            if first is None or (fixed and current != previous):
                first = i
            if best is None or i - first + 1 > best.closes:
                best = Run(first, i)
        previous = current
    return best


@dataclass(frozen=True)
class OverlapStats:
    closing_count: int
    known: int
    numerator: Fraction
    equal: int
    equal_run: Run | None
    fixed_run: Run | None

    @property
    def average(self) -> Fraction | None:
        return self.numerator / self.known if self.known else None

    @property
    def unequal(self) -> int:
        return self.known - self.equal


def window_stats(daily: tuple[Overlap, ...], window: Window) -> OverlapStats:
    data = daily[window.start + 1:window.end + 1]
    accessible = [x for item in data if (x := item.result) is not None]
    sets = [item.left if item.identical else None for item in data]
    return OverlapStats(len(data), len(accessible), sum(accessible, start=ZERO), sum(item.identical for item in data),
                        longest_run(sets, window.start + 1, fixed=False), longest_run(sets, window.start + 1, fixed=True))


@dataclass(frozen=True)
class PairStudy:
    pair: str
    daily: tuple[Overlap, ...]
    windows: tuple[tuple[Window, OverlapStats], ...]

    def stats(self, name: str) -> OverlapStats:
        return next(stats for window, stats in self.windows if window.name == name)


@dataclass(frozen=True)
class Study:
    start: Start
    pairs: tuple[PairStudy, ...]


def analyze(starts: Sequence[Start]) -> list[Study]:
    result = []
    for start in starts:
        histories = []
        for a, b in PAIRS:
            i, j = MODELS.index(a), MODELS.index(b)
            daily = tuple(overlap(close.books[i].post, close.books[j].post) for close in start.closes)
            histories.append(PairStudy(f"{a}-{b}", daily, tuple((win, window_stats(daily, win)) for win in start.all_windows())))
        result.append(Study(start, tuple(histories)))
    return result


@dataclass(frozen=True)
class Edges:
    total: OverlapStats
    core: OverlapStats
    head: OverlapStats
    tail: OverlapStats
    head_level: Fraction | None
    core_level: Fraction | None
    tail_level: Fraction | None
    head_effect: Fraction | None
    tail_effect: Fraction | None
    gap: Fraction | None
    head_persistent: tuple[frozenset[str], frozenset[str]]
    tail_persistent: tuple[frozenset[str], frozenset[str]]


def persistent(items: tuple[Overlap, ...]) -> tuple[frozenset[str], frozenset[str]]:
    if not items:
        return frozenset(), frozenset()
    a, b = items[0].left - items[0].right, items[0].right - items[0].left
    for item in items[1:]:
        a = a & (item.left - item.right)
        b = b & (item.right - item.left)
    return a, b


def edges(start: Start, history: PairStudy) -> Edges:
    total, core, head, tail = (history.stats(name) for name in ("YEAR", "CORE", "0", "12"))
    if (total.known != head.known + core.known + tail.known
            or total.numerator != head.numerator + core.numerator + tail.numerator):
        raise ArithmeticError("края и внутренние даты не складываются в год")
    head_level = head.numerator / total.known if total.known else None
    core_level = core.numerator / total.known if total.known else None
    tail_level = tail.numerator / total.known if total.known else None
    if core.average is not None and total.average is not None:
        head_effect = (head.numerator - head.known * core.average) / total.known
        tail_effect = (tail.numerator - tail.known * core.average) / total.known
        gap = total.average - core.average
        if head_effect + tail_effect != gap:
            raise ArithmeticError("вклад краев расходится с разностью средних")
    else:
        head_effect = tail_effect = gap = None
    first, last = start.windows[0], start.windows[-1]
    head_persistent = persistent(history.daily[first.start + 1:first.end + 2])
    tail_persistent = persistent(history.daily[last.start:last.end + 1])
    return Edges(total, core, head, tail, head_level, core_level, tail_level, head_effect, tail_effect, gap,
                 head_persistent, tail_persistent)
