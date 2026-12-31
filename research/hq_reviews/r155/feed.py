"""Годовые потери по известным на сигнале полугодовым множителям"""

from collections import deque
from fractions import Fraction
from math import isfinite, prod
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r134 import feed as archive
from r141.feed import BOOKS, N, YEAR

HISTORY = 60
HALF = YEAR // 2
PAIRS = HISTORY - YEAR + 1
LAST = N - YEAR
ORIGINS = LAST - HISTORY + 1
LIMIT = Fraction(1, 4)


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def dyadic(g):
    """Точное представление сохраненного месячного множителя binary64"""
    require(isfinite(g) and g > 0, "Множитель счета")
    return Fraction.from_float(float(g))


def summary(products, den):
    """Число строгих превышений и левый квантиль потери при равных массах"""
    require(len(products) > 0 and den > 0 and min(products) > 0, "Капитал")
    hits = sum(4 * p < 3 * den for p in products)
    threshold = sorted(products)[len(products) // 20]
    var = Fraction(den - threshold, den)
    require((var <= LIMIT) == (20 * hits <= len(products)), "Порог VaR")
    return hits, var


def origin(history, t):
    """Одинаковые маргинальные выборки для исходных и новых сочетаний"""
    require(len(history) == HISTORY and HISTORY <= t <= LAST, "Длина истории")
    six = tuple(prod(history[i : i + HALF]) for i in range(HISTORY - HALF + 1))
    unit = max(m.denominator for m in six)
    require(all(m > 0 and unit % m.denominator == 0 for m in six), "Шкала")
    numerators = tuple(m.numerator * (unit // m.denominator) for m in six)
    x, y = numerators[:PAIRS], numerators[HALF:]
    den = unit**2
    adjacent = tuple(a * b for a, b in zip(x, y, strict=True))
    independent = tuple(a * b for a in x for b in y)
    bad_adj, q_adj = summary(adjacent, den)
    bad_ind, q_ind = summary(independent, den)
    return dict(
        t=t,
        x=x,
        y=y,
        unit=unit,
        den=den,
        bad_adj=bad_adj,
        bad_ind=bad_ind,
        q_adj=q_adj,
        q_ind=q_ind,
    )


def frames(events, *, evaluate=False):
    """Сначала прогноз по префиксу, через 12 закрытий погашение его горизонта"""
    histories = {k: deque(maxlen=HISTORY) for k in BOOKS}
    inputs = {k: [] for k in BOOKS}
    outcomes = {k: [] for k in BOOKS}
    end = N if evaluate else LAST
    events = iter(events)
    for t in range(1, end + 1):
        kind, signal = next(events)
        target, closed = next(events)
        dates = (archive.DAYS[t - 1], archive.DAYS[t])
        require(
            kind == "signal"
            and target == "close"
            and (signal["job"]["day"], signal["job"]["end"]) == dates
            and (closed["day"], closed["end"]) == dates,
            "Порядок событий",
        )
        for book in BOOKS:
            item = closed["books"][book]
            require(item["missing_weight"] == 0, "Нет оценки положительной позиции")
            q = histories[book]
            q.append(dyadic(item["multiplier"]))
            if HISTORY <= t <= LAST:
                inputs[book].append(origin(tuple(q), t))
            if evaluate and t >= HISTORY + YEAR:
                index = len(outcomes[book])
                require(inputs[book][index]["t"] == t - YEAR, "Горизонт")
                outcomes[book].append(1 - prod(tuple(q)[-YEAR:]))
    require(
        next(events, None) is None and all(len(v) == ORIGINS for v in inputs.values()),
        "Окно",
    )
    rows = {k: tuple(v) for k, v in inputs.items()}
    if not evaluate:
        return rows
    require(all(len(s) == ORIGINS for s in outcomes.values()), "Число исходов")
    return rows, {k: tuple(v) for k, v in outcomes.items()}


def panel(root, *, evaluate=False):
    end = N if evaluate else LAST
    tape = archive.events(Path(root), with_close=True, through=archive.DAYS[end - 1])
    return frames(tape, evaluate=evaluate)
