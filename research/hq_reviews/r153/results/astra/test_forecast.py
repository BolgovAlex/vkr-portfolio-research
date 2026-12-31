"""Заданные искусственные структуры без поиска новых весов"""

import sys
import unittest
from copy import deepcopy
from math import log1p
from pathlib import Path
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r153 import feed
from r153.results.astra.api import _moments, forecast
from r153.results.astra.disclosure import components_safe, intervals_safe, signed_sums
from r153.results.astra.example import certificate, example, sample


class TestStructure(unittest.TestCase):
    def test_singular_and_nonoptimal(self):
        weights, paths = sample()
        centered = np.asarray(paths) - np.mean(paths, axis=0)
        cov = centered.T @ centered / len(paths)
        self.assertEqual(np.linalg.matrix_rank(cov), 1)
        for key in ("V", "E"):
            w = weights[key]
            self.assertAlmostEqual(feed.gap(cov, w), certificate(paths, w))
        self.assertEqual(feed.gap(cov, weights["V"]), 0)
        self.assertAlmostEqual(feed.gap(cov, weights["E"]), .00002048)
        self.assertGreater(feed.gap(cov, weights["E"]), feed.TOL)
        v, e = example()
        self.assertLess(v["variance_bp2"], e["variance_bp2"])
        self.assertGreater(v["loss_bp"], e["loss_bp"])
        self.assertAlmostEqual(e["variance_bp2"] - v["variance_bp2"], e["gap_bp2"] / 2)

    def test_tied_gradient_and_eight_names(self):
        singular = np.ones((10, 10)) * .001
        for w in ((.1,) * 8 + (0., 0.), (.08,) * 10):
            self.assertAlmostEqual(feed.gap(singular, w), 0)
        self.assertAlmostEqual(feed.gap(np.diag(np.arange(8.0)), (.1,) * 8), 0)
        with self.assertRaises(ValueError):
            feed.gap(singular, (.081,) * 10)

    def test_primary_sign_denominator_and_units(self):
        w, paths = sample()
        active = dict(ready=True, w=w, paths={"H": paths, "B": ((.05,) * 10,) * 2},
                      y={"E": .032, "V": .04})
        rows = (active,) * 205 + ({"ready": False},) * 65
        previous = deepcopy(active)
        got = forecast(rows)
        self.assertEqual(previous, active)
        self.assertEqual(set(got), {"var_H", "var_B", "loss_H", "loss_B", "mse", "low", "high"})
        self.assertAlmostEqual(got["var_H"], -.0032 ** 2)
        self.assertAlmostEqual(got["var_B"], 0)

        def loss(y):
            return y - log1p(y)

        h = loss(.04) - (loss(.0288) + loss(.0352)) / 2
        actual = loss(.04) - loss(.032)
        self.assertAlmostEqual(got["loss_H"], h)
        self.assertAlmostEqual(got["loss_B"], 0)
        for key in ("mse", "low", "high"):
            self.assertAlmostEqual(got[key], actual**2 - (h - actual)**2, places=17)

    def test_jensen_and_tail(self):
        self.assertEqual(_moments([.02] * 4)["jensen"], 0)
        self.assertGreater(_moments([1e-12, -1e-12])["jensen"], 0)
        a = _moments([-.8, .2, .2])
        self.assertAlmostEqual(a["loss"], a["level"] + a["jensen"])
        with self.assertRaises(ValueError):
            _moments([0, -1])

    def test_calendar_and_sparse_differences(self):
        draws = np.array([[0, 0, 1], [1, 0, 2], [1, 1, 2]])
        with patch.dict(feed.interval.__globals__, {"DAYS": range(4),
                                                    "block_indices": lambda n, b: draws}):
            result: dict = feed.interval([1., None, 3.], 6)
            self.assertEqual(result["n"], 2)
            self.assertAlmostEqual(result["low"], 1.05)
            self.assertAlmostEqual(result["high"], 2.95)
            with self.assertRaises(ValueError):
                feed.interval([None, None, 3.], 6)
        self.assertFalse(signed_sums(([1.] * 10, [2.] * 4 + [1.] * 6)))
        x = np.arange(10.) + 3
        cols = dict(level_H=x, jensen_H=x + 1, level_B=2 * x + 1 + np.eye(10)[0],
                    jensen_B=x**2, actual=x**3)
        self.assertFalse(components_safe(cols))
        ref = dict(n=10, support=(10, 10, 10))
        metrics = {k: 100 * x for k in ("sq_H", "sq_B", "var_H", "var_B")}
        with patch("r153.results.astra.disclosure.endpoint_weights",
                   side_effect=[(x, 2*x + 5), (x + np.eye(10)[0], x**2)]):
            self.assertFalse(intervals_safe([1.] * 10, {6: ref, 3: ref}, metrics))


if __name__ == "__main__":
    unittest.main()
