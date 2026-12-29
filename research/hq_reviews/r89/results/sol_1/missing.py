"""Точные границы правильности с общим неизвестным результатом выпуска"""

from dataclasses import dataclass
from fractions import Fraction
from itertools import product

from inputs import ObservedDay
from order import CONTRASTS, CRITERIA, DayKey, sign


METRICS = (*CRITERIA, *(name for name, _, _ in CONTRASTS))


def representatives(known: tuple[Fraction, ...], missing_count: int) -> tuple[Fraction, ...]:
    """По одному представителю уровней и до n упорядоченных точек в свободной области"""
    levels = sorted({Fraction(-1), *known})
    points = set(levels)
    for left, right in zip(levels, levels[1:]):
        points.update(left + (right - left) * Fraction(i, missing_count + 1) for i in range(1, missing_count + 1))
    points.update(levels[-1] + i for i in range(1, missing_count + 1))
    return tuple(sorted(points))


@dataclass(frozen=True)
class MetricBound:
    name: str
    low: Fraction
    high: Fraction
    low_example: tuple[Fraction, ...]
    high_example: tuple[Fraction, ...]


@dataclass(frozen=True)
class DayBounds:
    key: DayKey
    pairs: int
    known: int
    unknown_ids: tuple[str, ...]
    samples: int
    extrema: tuple[MetricBound, ...]


def value_list(scores: list[int]) -> list[int]:
    return [*scores, *(scores[a] - scores[b] for _, a, b in CONTRASTS)]


def bound_day(day: ObservedDay) -> DayBounds:
    if not day.complete_horizon:
        raise ValueError("нет завершенного горизонта для подстановки исходов")
    returns = list(day.returns)
    missing = tuple(i for i, value in enumerate(returns) if value is None)
    known = tuple(value for value in returns if value is not None)
    observed_scores = [0] * len(CRITERIA)
    pending = []
    observed_count = 0
    for pair in day.pairs:
        directions = pair.forecast.directions
        if pair.actual is None:
            i, j = pair.forecast.key[2:4]
            pending.append((i - 1, j - 1, directions))
        else:
            observed_count += 1
            for i, direction in enumerate(directions):
                observed_scores[i] += 1 + direction * pair.actual
    domains = representatives(known, len(missing))
    min_total: list[tuple[int, tuple[Fraction, ...]]] = []
    max_total: list[tuple[int, tuple[Fraction, ...]]] = []
    tried = 0
    for candidate in product(domains, repeat=len(missing)):
        tried += 1
        for i, value in zip(missing, candidate, strict=True):
            returns[i] = value
        scores = observed_scores.copy()
        for i, j, directions in pending:
            a, b = returns[i], returns[j]
            if a is None or b is None:
                raise ValueError("неизвестный исход не получил общего значения")
            winner = sign(a - b)
            for k, direction in enumerate(directions):
                scores[k] += 1 + direction * winner
        totals = value_list(scores)
        if tried == 1:
            min_total = [(value, candidate) for value in totals]
            max_total = min_total.copy()
        else:
            for n, value in enumerate(totals):
                if value < min_total[n][0]:
                    min_total[n] = (value, candidate)
                if value > max_total[n][0]:
                    max_total[n] = (value, candidate)
    denom = 2 * len(day.pairs)
    extrema = tuple(MetricBound(name, Fraction(low, denom), Fraction(high, denom), lower, upper)
                    for name, (low, lower), (high, upper) in zip(METRICS, min_total, max_total, strict=True))
    return DayBounds(day.forecast.key, len(day.pairs), observed_count,
                     tuple(day.forecast.securities[i] for i in missing), tried, extrema)


def directional_bounds(days: list[ObservedDay]) -> list[DayBounds]:
    return [bound_day(day) for day in days if day.complete_horizon]
