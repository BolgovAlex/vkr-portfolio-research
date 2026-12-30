"""Точное покрытие двух целей по гистограмме историй выпусков"""

from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction
from math import ceil


class Prefix:
    """Сжатые префиксы невозрастающих вкладов с учетом числа выпусков"""

    def __init__(self, counts):
        self.bins = tuple(sorted(((v, n) for v, n in counts.items() if n), reverse=True))
        self.ends = [0]
        self.weights = [0]
        for value, copies in self.bins:
            self.ends.append(self.ends[-1] + copies)
            self.weights.append(self.weights[-1] + value * copies)

    @property
    def size(self):
        return self.ends[-1]

    def top(self, size):
        if size == 0:
            return 0
        index = bisect_left(self.ends, size) - 1
        return self.weights[index] + (size - self.ends[index]) * self.bins[index][0]

    def marginal(self, rank):
        return self.bins[bisect_left(self.ends, rank) - 1][0]

    def need(self, target):
        if target <= 0:
            return 0
        index = bisect_left(self.weights, target) - 1
        value = self.bins[index][0]
        return self.ends[index] + (target - self.weights[index] + value - 1) // value

    def take(self, size):
        picked = {}
        for value, available in self.bins:
            copies = min(available, size)
            if copies == 0:
                break
            picked[value] = copies
            size -= copies
        return picked


def _quantity(value, field):
    if value is None or value in ("", "UNKNOWN"):
        return None
    try:
        if type(value) is int or isinstance(value, str):
            number = int(value)
        else:
            raise ValueError
    except ValueError as error:
        raise ValueError(f"{field} должно быть неотрицательным целым") from error
    if number < 0:
        raise ValueError(f"{field} должно быть неотрицательным целым")
    return number


def _histogram(rows):
    if rows is None:
        return None
    histogram = Counter()
    group = None
    incomplete = False
    for row in rows:
        try:
            uses, current, copies = (_quantity(row[name], name) for name in ("train_uses", "current", "issues"))
        except (KeyError, TypeError) as error:
            raise ValueError("Нужны поля train_uses, current и issues") from error
        if "years" in row or "scenario" in row:
            label = str(row.get("years")), row.get("scenario")
            if group is not None and label != group:
                raise ValueError("Нужна гистограмма одного горизонта и сценария")
            group = label
        if None in (uses, current, copies):
            incomplete = True
        elif copies:
            histogram[uses, current] += copies
    return None if incomplete else histogram


def _percent(value):
    if value is None or value in ("", "UNKNOWN"):
        return None
    if type(value) is not int and not isinstance(value, (str, Fraction)):
        raise ValueError("Процент должен быть точным числом от 0 до 100")
    try:
        percent = Fraction(value)
    except (ValueError, ZeroDivisionError) as error:
        raise ValueError("Процент должен быть точным числом от 0 до 100") from error
    if not 0 <= percent <= 100:
        raise ValueError("Процент должен быть от 0 до 100")
    return percent


def _axis(histogram, axis):
    counts = Counter()
    for point, copies in histogram.items():
        counts[point[axis]] += copies
    return Prefix(counts)


def _pick(ordered, histogram, size):
    chosen = {}
    for point in ordered:
        copies = min(size, histogram[point])
        if copies == 0:
            break
        chosen[point] = copies
        size -= copies
    return chosen


def coverage(chosen):
    return tuple(sum(point[axis] * copies for point, copies in chosen.items()) for axis in (0, 1))


def _enough(chosen, targets):
    return all(value >= target for value, target in zip(coverage(chosen), targets, strict=True))


def _two_groups(groups, slots, train, current):
    (low_c, low), (high_c, high) = sorted(groups, key=lambda group: group[0])
    step = high_c - low_c
    minimum = max(0, slots - low.size, -((low_c * slots - current) // step))
    maximum = min(slots, high.size)
    if minimum > maximum:
        return None
    # При добавлении одной истории из старшей группы отдача разности невозрастает
    while minimum < maximum:
        middle = (minimum + maximum) // 2
        if high.marginal(middle + 1) > low.marginal(slots - middle):
            minimum = middle + 1
        else:
            maximum = middle
    upper_count = minimum
    lower_count = slots - upper_count
    if high.top(upper_count) + low.top(lower_count) < train:
        return None
    return (lower_count, upper_count) if groups[0][0] == low_c else (upper_count, lower_count)


class _GroupedSearch:
    def __init__(self, histogram):
        by_current = defaultdict(Counter)
        for (train, current), copies in histogram.items():
            by_current[current][train] += copies
        groups = [(c, Prefix(train_counts)) for c, train_counts in by_current.items()]
        self.groups = tuple(sorted(groups, key=lambda group: (group[1].size, group[0])))
        self.suffix = []
        train_counts, current_counts = Counter(), Counter()
        for current, prefix in reversed(self.groups):
            current_counts[current] = prefix.size
            train_counts.update(dict(prefix.bins))
            self.suffix.append((Prefix(train_counts), Prefix(current_counts)))
        self.suffix.reverse()

    def _counts(self, index, slots, train, current):
        if slots == 0:
            return (0,) * (len(self.groups) - index) if train <= 0 and current <= 0 else None
        upper_train, upper_current = self.suffix[index]
        if slots > upper_train.size or upper_train.top(slots) < train or upper_current.top(slots) < current:
            return None
        remaining = len(self.groups) - index
        if remaining == 1:
            return (slots,)
        if remaining == 2:
            return _two_groups(self.groups[index:], slots, train, current)
        current_value, prefix = self.groups[index]
        minimum = max(0, slots - self.suffix[index + 1][0].size)
        maximum = min(slots, prefix.size)
        for copies in range(maximum, minimum - 1, -1):
            rest = self._counts(index + 1, slots - copies, train - prefix.top(copies),
                                current - current_value * copies)
            if rest is not None:
                return (copies, *rest)
        return None

    def select(self, size, targets):
        counts = self._counts(0, size, *targets)
        if counts is None:
            return None
        return {
            (train, current): picked for (current, prefix), copies in zip(self.groups, counts, strict=True)
            for train, picked in prefix.take(copies).items()
        }


@dataclass(frozen=True)
class Solution:
    lower: int
    upper: int
    targets: tuple[int, int]
    marginal: tuple[int, int]
    previous_caps: tuple[int | None, int | None]
    witness: dict[tuple[int, int], int]
    proof: str

    @property
    def minimum(self):
        return self.lower if self.lower == self.upper else None


def solve(rows, percent):
    """Вернуть границы, достижимое распределение и вид доказательства"""
    ratio = _percent(percent)
    histogram = _histogram(rows)
    if ratio is None or histogram is None:
        return None
    train, current = (_axis(histogram, axis) for axis in (0, 1))
    targets = tuple(ceil(axis.weights[-1] * ratio / 100) for axis in (train, current))
    minimum_train, minimum_current = (axis.need(goal) for axis, goal in zip((train, current), targets, strict=True))
    lower = max(minimum_train, minimum_current)
    train_order = sorted(histogram, reverse=True)
    current_order = sorted(histogram, key=lambda point: (point[1], point[0]), reverse=True)
    witness = _pick(train_order, histogram, lower)
    if not _enough(witness, targets):
        witness = _pick(current_order, histogram, lower)
    if _enough(witness, targets):
        method = "EMPTY_TARGET" if lower == 0 else "MARGINAL_BOUND"
        upper = lower
    else:
        only_train = _pick(train_order, histogram, minimum_train)
        only_current = _pick(current_order, histogram, minimum_current)
        witness = dict(Counter(only_train) | Counter(only_current))
        upper = sum(witness.values())
        search = _GroupedSearch(histogram)
        while lower < upper:
            budget = (lower + upper) // 2
            candidate = search.select(budget, targets)
            if candidate is None:
                lower = budget + 1
            else:
                witness, upper = candidate, budget
        method = "GROUPED_PREFIX"
    previous_caps = tuple(axis.top(lower - 1) if lower else None for axis in (train, current))
    return Solution(lower, upper, targets, (minimum_train, minimum_current), previous_caps, witness, method)


def joint(rows, percent):
    """Вернуть минимальное число выпусков, покрывающее каждую цель на percent процентов"""
    result = solve(rows, percent)
    return result.minimum if result is not None else None
