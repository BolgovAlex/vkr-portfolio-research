import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import numpy as np
from r132 import feed
from r132.results.astra import api


def direct(history, nodes):
    # Прямые подсчеты вместо сортировочного поиска, формула отрезка вместо interp
    n = len(history)
    values = []
    levels = (1, 5, 10, 25, 50, 75, 90, 95, 99)
    for row in history:
        result = []
        for j, v in enumerate(row):
            a = sum(1 for x in history if x[j] < v)
            b = sum(1 for x in history if x[j] == v)
            p = min(95, max(5, 50 * (2*a + b) / n))
            i = next(i for i, t in enumerate(levels) if t >= p)
            q = sorted(nodes[j])
            w = (p-levels[i-1]) / (levels[i]-levels[i-1])
            result.append(max(-1., q[i-1] * (1-w) + q[i] * w))
        values.append(result)
    return values


class Tails(unittest.TestCase):
    def test_duplicates_and_reversed_nodes(self):
        history = [[i//3, 10-i%7, -0.5+i/100] for i in range(60)]
        history[0] = history[1]
        q = [[1, -0.1, 0.3, 0.7, 0.6, -0.8, -0.4, 0.5, 0.01]] * 3
        y = api.scenarios(dict(history=history), q)
        np.testing.assert_allclose(y, direct(history, q), atol=2e-15, rtol=0)
        np.testing.assert_array_equal(y[0], y[1])
        np.testing.assert_array_equal(y, api.scenarios(dict(history=history), np.array(q)[:, ::-1]))

    def test_equal_ranks(self):
        job = dict(history=[[0.2, 0.3]]*40)
        q = [[0, 1, 2, 3, 4, 5, 6, 7, 8]] * 2
        np.testing.assert_array_equal(api.ranks(job), np.full((40, 2), 0.5))
        np.testing.assert_array_equal(api.scenarios(job, q), np.full((40, 2), 4.0))
        _, m = api.matrices(dict(job, ready=True), q)
        self.assertEqual(m["B"]["comparable"], 0)

    def test_beyond_outer_nodes(self):
        job = dict(history=[[i/10] for i in range(60)])
        q = [[i/100 for i in range(9)]]
        a = api.scenarios(job, q)
        self.assertEqual(a[0, 0], 0.01)
        self.assertEqual(a[-1, 0], 0.07)
        self.assertGreater(feed.scenarios(job, q)[-1, 0], 0.08)
        np.testing.assert_array_equal(a[3:-3], feed.scenarios(job, q)[3:-3])

    def test_floor_after_interpolation(self):
        q = [[-3., -2., -1.6, -0.4, 0, 0.1, 0.2, 0.3, 0.4]]
        a = api.interpolate(np.array([[.01],[.125],[.20],[.99]]), q)
        np.testing.assert_allclose(a[:, 0], [-1, -1, -.8, .3], atol=1e-14)
        with self.assertRaises(ValueError):
            api.scenarios(dict(history=[[-1.001]]), q)
        with self.assertRaises(ValueError):
            api.scenarios(dict(history=[[-1.]]), [[np.nan]*9])

    def test_dependency(self):
        a = np.arange(60) / 100
        job = dict(history=np.stack((a, a[::-1], a**2), axis=1), ready=True)
        knots = feed.historical(job)
        alt, sums = api.matrices(job, knots)
        self.assertIs(alt["M"], alt["H"])
        self.assertEqual(sums["H"], sums["B"])
        r = sums["H"]
        ref = feed.scenarios(job, knots)
        self.assertEqual(r["cells"], 180)
        self.assertEqual(r["pairs"], 3)
        self.assertEqual(r["up"] + r["down"], np.count_nonzero(ref != alt["H"]))
        self.assertAlmostEqual(r["rho1"], np.corrcoef(alt["H"].T)[np.triu_indices(3, 1)].sum())
        self.assertAlmostEqual(r["sd0"], ref.std(axis=0).sum())
        self.assertEqual(api.matrices(dict(ready=False), None), ({}, {}))
