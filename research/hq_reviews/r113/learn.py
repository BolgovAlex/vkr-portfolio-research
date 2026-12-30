"""Последовательный прогноз по уже переданным отметкам TEST."""

from collections import deque
from fractions import Fraction
from itertools import product

LAGS = (1, 3, 6, 9)
CUTS = (0, 25, 50, 100, 200, 500)
GRID = tuple(product(LAGS, CUTS))


def need(ok, where):
    if not ok:
        raise ValueError(f"STOP {where}")


def change(now, previous):
    return 10000 * (now - previous) // previous


def features(history, t, key):
    return {lag: change(history[t][key], history[t - lag][key]) for lag in LAGS}


def block(samples):
    """Достаточные статистики за один прошлый шаг для повторного использования."""
    y = [label for row, label in samples]
    left = []
    totals = []
    for lag, cut in GRID:
        ix = [i for i, (row, _) in enumerate(samples) if row[lag] <= cut]
        left.append(sum(1 << i for i in ix))
        totals.append(sum(y[i] for i in ix))
    cross = [[(u & v).bit_count() for v in left] for u in left]
    return len(y), sum(y), totals, cross


def fit(history):
    """Суммы остатков в листьях через пересечения с предыдущими разбиениями."""
    n = sum(d[0] for d in history)
    total = sum(d[1] for d in history)
    need(n > 0, "empty train")
    start = Fraction(total, n)
    size = range(len(GRID))
    cross = [[sum(d[3][i][j] for d in history) for j in size] for i in size]
    residuals = [sum(d[2][i] for d in history) - start * cross[i][i] for i in size]
    trees = []
    for _ in range(4):
        # Средний остаток равен нулю до и после каждого шага
        best = None
        for i in size:
            count = cross[i][i]
            if count in (0, n):
                continue
            gain = residuals[i] ** 2 * n / (count * (n - count))
            if best is None or gain > best[0]:
                best = gain, i, count
        if best is None:
            break
        _, j, count = best
        a = residuals[j] / count
        b = -residuals[j] / (n - count)
        trees.append((*GRID[j], count, a, b))
        for i in size:
            residuals[i] -= (a * cross[i][j] + b * (cross[i][i] - cross[i][j])) / 2
    return start, trees


def predict(model, x):
    start, trees = model
    return start + sum((a if x[lag] <= cut else b) / 2 for lag, cut, _, a, b in trees)


def ranked(scores):
    return sorted(scores, key=lambda key: (-scores[key], key))


class Rolling:
    def __init__(self):
        self.prices = {}
        self.names = {}
        self.blocks = deque(maxlen=60)
        self.responses = deque(maxlen=60)
        self.step = -1

    def add(self, t, active, marks):
        need(type(t) is int and t == self.step + 1 and t < 600, "order")
        need(
            len(active) == len(set(active)) == 500 and set(active) <= marks.keys(),
            "active",
        )
        need(
            len(marks) == 600 and all(type(v) is int and v > 0 for v in marks.values()),
            "marks",
        )
        if t:
            need(marks.keys() == self.prices[t - 1].keys(), "universe")
        self.step = t
        self.prices[t] = dict(marks)
        self.names[t] = tuple(active)
        s = t - 2
        if s >= 11:
            y = {k: change(self.prices[s + 1][k], self.prices[s][k]) for k in marks}
            self.responses.append(y)
            self.blocks.append(
                block([(features(self.prices, s, k), y[k]) for k in self.names[s]])
            )
        if t >= 12:
            del self.prices[t - 12], self.names[t - 12]

    def forecast(self):
        t = self.step
        need(t >= 72 and len(self.blocks) == 60, "warmup")
        keys = self.names[t]
        model = fit(self.blocks)
        x = {k: features(self.prices, t, k) for k in keys}
        hist = {k: sum(day[k] for day in self.responses) for k in keys}
        boosted = {k: predict(model, x[k]) for k in keys}
        h = ranked(hist)
        b = ranked(boosted)
        signal = {
            "step": t,
            "active": keys,
            "h": tuple(h[:8]),
            "b": tuple(b[:8]),
            "marks": self.prices[t].copy(),
        }
        return signal, model, x, hist, boosted
