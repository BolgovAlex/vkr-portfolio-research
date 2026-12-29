"""Точная просадка ряда и соединение сводок соседних частей"""

from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from functools import reduce
from typing import Iterable, Iterator, Sequence


@dataclass(frozen=True)
class Point:
    day: date
    nav: Fraction


@dataclass(frozen=True)
class Episode:
    peak: Point
    trough: Point

    @property
    def loss(self) -> Fraction:
        return (self.peak.nav - self.trough.nav) / self.peak.nav


@dataclass(frozen=True)
class Summary:
    first: Point
    last: Point
    high: Point
    low: Point
    worst: Episode | None

    @property
    def loss(self) -> Fraction:
        return self.worst.loss if self.worst else Fraction(0)


def later_high(left: Point, right: Point) -> Point:
    return max(left, right, key=lambda point: (point.nav, point.day))


def earlier_low(left: Point, right: Point) -> Point:
    return min(left, right, key=lambda point: (point.nav, point.day))


def decline(peak: Point, trough: Point) -> Episode | None:
    return Episode(peak, trough) if peak.nav > trough.nav else None


def worst_of(*episodes: Episode | None) -> Episode | None:
    return min(
        (episode for episode in episodes if episode is not None),
        key=lambda episode: (-episode.loss, episode.trough.day, -episode.peak.day.toordinal()),
        default=None,
    )


def running_peaks(points: Iterable[Point]) -> Iterator[tuple[Point, Point]]:
    high = previous = None
    for point in points:
        if point.nav <= 0:
            raise ValueError(f"NAV должен быть положительным на {point.day}")
        if previous is not None and point.day <= previous.day:
            raise ValueError(f"Даты должны строго возрастать на {point.day}")
        high = point if high is None else later_high(high, point)
        yield point, high
        previous = point


def summarize(points: Sequence[Point]) -> Summary:
    if not points:
        raise ValueError("Для сводки нужно хотя бы одно закрытие")
    first = low = points[0]
    worst = None
    for last, high in running_peaks(points):
        low = earlier_low(low, last)
        worst = worst_of(worst, decline(high, last))
    return Summary(first, last, high, low, worst)


def merge(left: Summary, right: Summary) -> Summary:
    """Общая граница должна совпадать по дате и NAV"""
    if left.last != right.first:
        raise ValueError("Соседние сводки должны иметь одинаковое граничное закрытие")
    cross = decline(left.high, right.low)
    return Summary(
        left.first, right.last,
        later_high(left.high, right.high),
        earlier_low(left.low, right.low),
        worst_of(left.worst, right.worst, cross),
    )


def _balanced_merge(parts: Sequence[Summary]) -> Summary:
    if len(parts) == 1:
        return parts[0]
    middle = len(parts) // 2
    return merge(_balanced_merge(parts[:middle]), _balanced_merge(parts[middle:]))


def join_orders(parts: Sequence[Summary]) -> dict[str, Summary]:
    if not parts:
        raise ValueError("Для соединения нужна хотя бы одна часть")
    return {
        "LEFT": reduce(merge, parts),
        "RIGHT": reduce(lambda right, left: merge(left, right), reversed(parts)),
        "BALANCED": _balanced_merge(parts),
    }


def recovery(episode: Episode | None, points: Iterable[Point]) -> date | None:
    if episode is None:
        return None
    return next(
        (point.day for point in points if point.day > episode.trough.day and point.nav >= episode.peak.nav),
        None,
    )
