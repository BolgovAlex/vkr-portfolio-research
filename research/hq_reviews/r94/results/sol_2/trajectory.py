"""Точные дневные просадки и последовательности отставания"""

from dataclasses import dataclass
from fractions import Fraction
from itertools import groupby


@dataclass(frozen=True)
class Underwater:
    first: int
    last: int
    peak: int
    trough: int
    recovery: int | None


@dataclass(frozen=True)
class Lag:
    side: str
    first: int
    last: int
    worst: int
    parity_or_lead: int | None
    strict_lead: int | None

    @property
    def days(self):
        return self.last - self.first + 1


@dataclass(frozen=True)
class BookTrace:
    dates: tuple[str, ...]
    levels: tuple[Fraction, ...]
    peaks: tuple[int, ...]
    drawdowns: tuple[Fraction, ...]
    episodes: tuple[Underwater, ...]

    @property
    def worst(self):
        return max(self.episodes, key=lambda row: self.drawdowns[row.trough], default=None)

    @property
    def depth(self):
        return max(self.drawdowns)


@dataclass(frozen=True)
class PairTrace:
    left: BookTrace
    right: BookTrace
    capital_gap: tuple[Fraction, ...]
    dd_gap: tuple[Fraction, ...]
    lags: tuple[Lag, ...]

    @property
    def dates(self):
        return self.left.dates


def sections(values):
    """Непрерывные блоки по одинаковым признакам"""
    for key, block in groupby(enumerate(values), key=lambda item: item[1]):
        first, _ = next(block)
        last = first
        for index, _ in block:
            last = index
        yield key, first, last


def book_trace(dates, nav):
    if not dates or len(nav) != len(dates) or any(value <= 0 for value in nav):
        raise ValueError("Нужны положительные оценки на всех закрытиях")
    if any(left >= right for left, right in zip(dates, dates[1:])):
        raise ValueError("Даты закрытий должны строго возрастать")
    levels = tuple(Fraction(value, nav[0]) for value in nav)
    peaks, depths = [], []
    peak = 0
    for index, value in enumerate(levels):
        if value >= levels[peak]:
            peak = index
        peaks.append(peak)
        depths.append(1 - value / levels[peak])
    waves = []
    for below, first, last in sections(bool(depth) for depth in depths):
        if below:
            trough = max(range(first, last + 1), key=depths.__getitem__)
            recovery = last + 1 if last + 1 < len(nav) else None
            waves.append(Underwater(first, last, peaks[trough], trough, recovery))
    return BookTrace(tuple(dates), levels, tuple(peaks), tuple(depths), tuple(waves))


def sign(value):
    return (value > 0) - (value < 0)


def pair_trace(left, right):
    if left.dates != right.dates:
        raise ValueError("Две книги должны иметь те же закрытия")
    cap = tuple(a - b for a, b in zip(left.levels, right.levels, strict=True))
    dd = tuple(a - b for a, b in zip(left.drawdowns, right.drawdowns, strict=True))
    signs = tuple(map(sign, cap))
    lags = []
    for direction, first, last in sections(signs):
        if not direction:
            continue
        worst = max(range(first, last + 1), key=lambda i: abs(cap[i]))
        meeting = last + 1 if last + 1 < len(cap) else None
        lead = next((i for i in range(last + 1, len(cap)) if signs[i] == -direction), None)
        lags.append(Lag("LEFT" if direction < 0 else "RIGHT", first, last, worst, meeting, lead))
    return PairTrace(left, right, cap, dd, tuple(lags))


def pick_extreme(values, high):
    order = max if high else min
    return order(range(len(values)), key=values.__getitem__)
