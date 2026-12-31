"""Фиксированный квантильный бустинг для готового входа R131"""

from datetime import date
from math import lcm

import numpy as np

from r131 import feed


PERCENT = tuple(round(q * 100) for q in feed.LEVELS)
DECILES = tuple(range(10, 100, 10))
LEAF = 60
STEPS = 8
RATE = 0.2


class Months:
    """Масса месяца равна единице, целые веса для точных сравнений"""

    def __init__(self, sizes):
        sizes = tuple(map(int, sizes))
        if not 1 <= len(sizes) <= 60 or min(sizes) < 1:
            raise ValueError("Размеры месяцев")
        self.count = len(sizes)
        self.index = np.repeat(np.arange(self.count), sizes)
        common = lcm(*sizes)
        self.unit = np.array([common // n for n in sizes], dtype=object)
        self.total = common * self.count
        # Сумма даже после умножения на 100 умещается в знаковый int64
        self.fast = np.repeat(np.array([(1 << 49) // n for n in sizes], dtype=np.int64), sizes)

    def mass(self, ids):
        counts = np.bincount(self.index[ids], minlength=self.count)
        return int(counts.astype(object) @ self.unit)

    def quantiles(self, values, levels, ids=None):
        """Первая точка с накопленной массой не менее p/100, включая равенство"""
        order = np.argsort(values) if ids is None else ids[np.argsort(values[ids])]
        if not order.size:
            raise ValueError("Пустой лист")
        cumulative = np.cumsum(self.fast[order])
        total = int(cumulative[-1])
        targets = np.asarray(levels, dtype=np.int64) * total
        indices = np.searchsorted(cumulative, (targets + 99) // 100)
        # Погрешность каждого округленного вниз веса < 1 единицы шкалы
        # Для близкого края пересчитываем обе границы по точным массам
        exact = None
        radius = 100 * len(order)
        for k, p in enumerate(levels):
            i = int(indices[k])
            target = int(targets[k])
            if ((i and target - 100 * int(cumulative[i-1]) <= radius)
                    or 100 * int(cumulative[i]) - target <= radius):
                if exact is None:
                    exact = self.total if ids is None else self.mass(order)
                while i and 100 * self.mass(order[:i]) >= p * exact:
                    i -= 1
                while 100 * self.mass(order[:i+1]) < p * exact:
                    i += 1
                indices[k] = i
        return values[order[indices]]


class Cuts:
    """Децили и принадлежность строк интервалам общие для девяти моделей"""

    def __init__(self, x, months):
        self.months = months
        self.grids = []
        self.options = []
        self.rejected = 0
        for column, values in enumerate(x.T):
            cuts = np.unique(months.quantiles(values, DECILES))
            width = len(cuts) + 1
            bins = np.searchsorted(cuts, values, side="left")
            cells = months.index * width + bins
            counts = self._prefix(cells, width, None)
            sizes = counts.sum(axis=0)
            valid = np.flatnonzero((sizes >= LEAF) & (len(x) - sizes >= LEAF))
            self.rejected += len(cuts) - len(valid)
            if not len(valid):
                continue
            self.grids.append((cells, width, valid))
            left = counts[:, valid].T.astype(object) @ months.unit
            for i, weight in zip(valid, left, strict=True):
                mass = int(weight)
                self.options.append((column, cuts[i], mass, mass * (months.total - mass)))

    def _prefix(self, cells, width, flags):
        n = self.months.count
        a = np.bincount(cells, weights=flags, minlength=n * width)
        return np.cumsum(a.reshape(n, width)[:, :-1], axis=1, dtype=np.int64)

    def best(self, below):
        """q сокращается в разности средних градиентов, сравнение без допуска"""
        if not self.options or not below.any() or below.all():
            return None
        months = self.months
        flags = below.astype(np.float64)
        total_bad = months.mass(below)
        prefix = [self._prefix(cells, width, flags)[:, valid]
                  for cells, width, valid in self.grids]
        bad = np.concatenate(prefix, axis=1).T.astype(object) @ months.unit
        largest, denom, chosen = 0, 1, None
        for (j, cut, left, product), count in zip(self.options, bad, strict=True):
            num = (int(count) * months.total - total_bad * left) ** 2
            if num * denom > largest * product:
                largest, denom, chosen = num, product, (j, cut)
        return chosen


def train(x, y, current, sizes):
    """Расчет одного сигнала, без сохранения моделей между датами"""
    months = Months(sizes)
    grid = Cuts(x, months)
    starts = months.quantiles(y, PERCENT)
    nodes = np.broadcast_to(starts, (len(current), len(starts))).copy()
    steps = []
    for k, (p, start) in enumerate(zip(PERCENT, starts, strict=True)):
        fitted = np.full(y.shape, start, dtype=np.float64)
        count = 0
        for _ in range(STEPS):
            best = grid.best(y < fitted)
            if best is None:
                break
            j, cut = best
            left = x[:, j] <= cut
            residual = y - fitted
            shifts = [RATE * months.quantiles(residual, (p,), np.flatnonzero(side))[0]
                      for side in (left, ~left)]
            fitted += np.where(left, *shifts)
            nodes[:, k] += np.where(current[:, j] <= cut, *shifts)
            count += 1
        steps.append(count)
    if not np.isfinite(nodes).all():
        raise ValueError("Неконечный прогноз")
    return nodes, tuple(steps), grid.rejected


def _inputs(job, blocks):
    if not isinstance(job, dict) or job.get("ready") is not True:
        raise ValueError("Для прогноза требуется допущенное задание")
    day = job["day"]
    if day not in feed.DAYS or job["end"] != feed.CALENDAR[feed.DAYS.index(day)+1]:
        raise ValueError("Границы сигнала")
    feed.check_job({**job, "dates": list(job["dates"])}, day)
    if not 36 <= len(blocks) == job["good"] <= 60:
        raise ValueError("Число учебных месяцев")
    t = date.fromisoformat(day)
    xx, yy, sizes = [], [], []
    previous = None
    for block in blocks:
        end = block["day"]
        d = date.fromisoformat(end)
        lag = (t.year - d.year) * 12 + t.month - d.month
        if (d.isoformat() != end or not 1 <= lag <= 60 or end >= day
                or (previous and previous[:7] >= end[:7])
                or (end >= feed.FIRST and end not in feed.DAYS)):
            raise ValueError("Недопустимый учебный месяц")
        previous = end
        x = np.asarray(block["x"], dtype=np.float64)
        y = np.asarray(block["y"], dtype=np.float64)
        if (y.ndim != 1 or y.size < LEAF or x.shape != (y.size, len(feed.FIELDS))
                or not np.isfinite(x).all() or not (x[:, 1] > 0).all()
                or not np.isfinite(y).all() or y.min() < -1):
            raise ValueError("Некорректный учебный блок")
        xx.append(x)
        yy.append(y)
        sizes.append(len(y))
    return np.concatenate(xx), np.concatenate(yy), np.asarray(job["features"], dtype=np.float64), sizes


def fit(job, blocks):
    """Результат forecast с дополнительными счетчиками для авторского отчета"""
    try:
        x, y, current, sizes = _inputs(job, blocks)
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            return train(x, y, current, sizes)
    except (KeyError, TypeError, IndexError, OverflowError, FloatingPointError) as err:
        raise ValueError("Нарушена структура входа или арифметика прогноза") from err


def forecast(job, blocks):
    """Сырые узлы float64 в порядке job['keys'] и feed.LEVELS"""
    return fit(job, blocks)[0]
