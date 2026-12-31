"""Вымышленные блоки, независимый расчет без группировки по децилям"""

import sys
import unittest
from copy import deepcopy
from fractions import Fraction as Q
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r131 import feed
from r131.results.astra import api, evaluate


def example() -> tuple[dict, tuple[dict, ...]]:
    job = dict(day=feed.LAST, end=feed.END, size=8, good=36, common=36, ready=True,
               keys=tuple(f"ZZ{j}" for j in range(8)), dates=list(feed.DAYS[-37:-1]),
               links={}, history=[[0.0]*8 for _ in range(36)],
               features=[[j, 1, 0, 0] for j in range(8)])
    blocks = tuple(dict(day=day, x=[[i % 7, 1, 0, 0] for i in range(60+j)],
                        y=[(i % 7 - 3) / 10 for i in range(60+j)])
                   for j, day in enumerate(job["dates"]))
    return job, blocks


def reference(x, y, target, sizes):
    """Малая прямая проверка, массы через рациональные числа"""
    w = [Q(1, count) for count in sizes for _ in range(count)]
    all_rows = list(range(len(y)))

    def quantile(values, ids, p):
        threshold = Q(p, 100)*sum(w[i] for i in ids)
        mass = Q()
        for i in sorted(ids, key=lambda a: values[a]):
            mass += w[i]
            if mass >= threshold:
                return values[i]
        raise AssertionError("Пустая квантиль")

    options = []
    for j in range(4):
        for cut in sorted({quantile(x[:, j], all_rows, p) for p in range(10, 100, 10)}):
            left = [i for i in all_rows if x[i, j] <= cut]
            right = [i for i in all_rows if x[i, j] > cut]
            if min(len(left), len(right)) >= 60:
                options.append((j, cut, left, right))
    nodes = []
    for p in (1, 5, 10, 25, 50, 75, 90, 95, 99):
        init = quantile(y, all_rows, p)
        fit = np.full(len(y), init)
        prediction = np.full(len(target), init)
        for _ in range(8):
            negative = [Q(p, 100) - int(a < b) for a, b in zip(y, fit)]

            def explained(ids):
                return sum(w[i] * negative[i] for i in ids)**2 / sum(w[i] for i in ids)

            best, split = explained(all_rows), None
            for j, cut, left, right in options:
                gain = explained(left) + explained(right)
                if gain > best:
                    best, split = gain, (j, cut, left, right)
            if split is None:
                break
            j, cut, left, right = split
            error = y - fit
            for ids, mask in ((left, target[:, j] <= cut), (right, target[:, j] > cut)):
                shift = .2 * quantile(error, ids, p)
                fit[ids] += shift
                prediction[mask] += shift
        nodes.append(prediction)
    return np.array(nodes).T


class Weighted(unittest.TestCase):
    def test_exact_month_boundary_not_row_median(self):
        y = np.repeat([2.0, 3.0], [61, 127])
        months = api.Months([61, 127])
        self.assertEqual(months.quantiles(y, (50,))[0], 2)
        self.assertEqual(np.median(y), 3)
        # В листе от каждого месяца остается различное число строк
        subset = np.r_[0:40, 61:136]
        self.assertEqual(months.quantiles(y, (50,), subset)[0], 2)

    def test_dense_left_quantiles(self):
        sizes = [61, 67, 109, 113]
        y = np.array([i % 9 for i in range(sum(sizes))], dtype=float)
        months = api.Months(sizes)
        weights = [Q(1, n) for n in sizes for _ in range(n)]
        for ids in (np.arange(len(y)), np.arange(2, len(y), 3)):
            order = sorted(ids, key=lambda i: y[i])
            cum = []
            a = Q()
            for i in order:
                a += weights[i]
                cum.append(a)
            levels = tuple(range(1, 100))
            expected = [next(y[i] for i, t in zip(order, cum) if 100*t >= p*a) for p in levels]
            np.testing.assert_array_equal(months.quantiles(y, levels, ids), expected)

    def test_60_in_each_leaf_tied_features(self):
        x = np.repeat([0., 1.], 60)
        grid = api.Cuts(np.column_stack((x, x, x, x)), api.Months([60, 60]))
        self.assertEqual(grid.best(x > 0), (0, 0.0))
        self.assertIsNone(grid.best(np.tile([True, False], 60)))
        x[59] = 1
        grid = api.Cuts(x[:, None], api.Months([60, 60]))
        self.assertIsNone(grid.best(x > 0))

    def test_lower_threshold_on_equal_gain(self):
        x = np.repeat([0., 1., 2.], 60)
        grid = api.Cuts(x[:, None], api.Months([60]*3))
        self.assertEqual(grid.best(x == 1), (0, 0.0))

    def test_no_gain_and_equal_nodes(self):
        x = np.ones((120, 4))
        nodes, steps, _ = api.train(x, np.full(120, -1.0), x[:8], [60, 60])
        np.testing.assert_array_equal(nodes, np.full((8, 9), -1.0))
        self.assertEqual(steps, (0,)*9)

    def test_direct_oracle_all_steps(self):
        sizes = [60, 107, 71]
        i = np.arange(sum(sizes))
        x = np.column_stack((i % 4, 1 + (i*3) % 7, i % 4, i % 2)).astype(float)
        y = ((i*11) % 13 + 4*(i % 4) - 7) / 50
        out, steps, _ = api.train(x, y, x[:11], sizes)
        np.testing.assert_array_equal(out, reference(x, y, x[:11], sizes))
        self.assertIn(8, steps)


class Contract(unittest.TestCase):
    def test_immutable_and_repeat(self):
        job, blocks = example()
        original = deepcopy((job, blocks))
        raw = api.forecast(job, blocks)
        self.assertEqual(raw.shape, (8, 9))
        self.assertEqual(raw.dtype, np.float64)
        self.assertEqual((job, blocks), original)
        np.testing.assert_array_equal(raw, api.forecast(job, blocks))

    def test_signal_is_not_training_data(self):
        job, blocks = example()
        for day in (job["day"], job["end"], blocks[-2]["day"]):
            with self.assertRaises(ValueError):
                api.forecast(job, blocks[:-1]+({**blocks[-1], "day": day},))
        with self.assertRaises(ValueError):
            api.forecast({**job, "ready": False}, ())
        with self.assertRaises(ValueError):
            api.forecast(job, blocks[1:])

    def test_invalid_is_stop_not_silent_drop(self):
        for v in (None, float("nan"), -1.001):
            job, blocks = example()
            blocks[0]["y"][0] = v
            with self.assertRaises(ValueError):
                api.forecast(job, blocks)
        job, blocks = example()
        job["history"][0][0] = -1.1
        with self.assertRaises(ValueError):
            api.forecast(job, blocks)
        job, blocks = example()
        blocks[0]["x"][0][1] = 0
        with self.assertRaises(ValueError):
            api.forecast(job, blocks)

    def test_outcome_substitution_does_not_change_forecast(self):
        job, blocks = example()
        prefix = [(dict(day=d, end=e, keys=(), size=0, common=0, good=0, ready=False), ())
                  for d, e in zip(feed.DAYS[:-1], feed.DAYS[1:])]
        saved, dates, errors = evaluate.freeze(prefix + [(job, blocks)])
        saved, dates = saved[-1:], dates[-1:]
        self.assertFalse(errors)
        fixed = saved[0][1]["nodes"].copy()
        answers = []
        for v in (0.25, -0.5):
            out = dict(start=job["day"], day=job["end"],
                       rows={k: {"values": {"s02": v}} for k in job["keys"]})
            scores = evaluate.match(saved, deepcopy(dates), errors, [out])
            self.assertFalse(errors)
            self.assertEqual(len(scores), 1)
            answers.append(evaluate.average(scores))
            np.testing.assert_array_equal(saved[0][1]["nodes"], fixed)
        self.assertFalse(np.array_equal(*answers))
