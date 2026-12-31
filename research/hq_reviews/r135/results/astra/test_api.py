import sys
import unittest
from pathlib import Path
from copy import deepcopy

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r135 import feed
from r135.results.astra import api


def artificial() -> dict:
    x = np.zeros((4, 6))
    x[:, :2] = [[-.25, -.25], [-.25, .25], [.25, -.25], [.25, .25]]
    y = np.array([-.375, -.125, .125, .375])
    train = tuple(dict(day=f"{year}-01-01", end=f"{year}-02-01", X=x, y=y)
                  for year in range(1990, 2014))
    return dict(train=train, rank_ok=True, day="2014-01-01", features=x.copy())


class Trees(unittest.TestCase):
    def test_depth_and_learning_rate(self):
        s = artificial()
        before = deepcopy(s)
        scores, info = api.forecast(s)
        self.assertEqual(set(scores), {"stumps", "trees"})
        for key, value in api.predict(s).items():
            np.testing.assert_array_equal(value, scores[key])
        np.testing.assert_allclose(scores["trees"], s["train"][0]["y"] * (1 - .95**32),
                                   rtol=0, atol=1e-15)
        self.assertEqual(info["trees"]["mixed_trees"], 32)
        self.assertEqual(info["trees"]["depth_two"], 32)
        self.assertEqual(info["trees"]["second_splits"], 64)
        self.assertEqual(info["stumps"]["depth_two"], 0)
        # На каждом шаге пень уменьшает большую из двух ортогональных компонент
        a, b = .25, .125
        for _ in range(32):
            if a >= b:
                a *= .95
            else:
                b *= .95
        np.testing.assert_allclose(scores["stumps"], (.25-a)*np.array([-1,-1,1,1])
                                   + (.125-b)*np.array([-1,1,-1,1]), rtol=0, atol=1e-15)
        np.testing.assert_array_equal(s["features"], before["features"])
        for pair in zip(s["train"], before["train"], strict=True):
            for name in ("X", "y"):
                np.testing.assert_array_equal(pair[0][name], pair[1][name])

    def test_first_equal_gain_and_twenty(self):
        y = np.repeat([-.25, .25], 20)
        _, mass, target = api.statistics(y, np.full(40, 4))
        root = (1 << 40) - 1
        left = (1 << 20) - 1
        self.assertEqual(api.split(root, [left, root ^ left], mass, target), 0)
        self.assertIsNone(api.split(root, [left >> 1], mass, target))
        self.assertIsNone(api.split(root, [root ^ (left >> 1)], mass, target))
        self.assertIsNone(api.split(root, [left], mass, lambda g: 3 * mass(g)))
        self.assertIsNone(api.split(root >> 1, [left], mass, target))

    def test_threshold_equality(self):
        s = artificial()
        s["features"] = np.zeros((3, 6))
        s["features"][:,0] = [-.25, -.24, .3]
        p = api.predict(s)["stumps"]
        self.assertLess(p[0], p[1])
        self.assertEqual(p[1], p[2])

    def test_date_mass(self):
        # Один месяц из двух строк и один из четырех получают одинаковый вес
        unit, mass, target = api.statistics(np.array([.25, -.25, .125, -.125, .375, -.375]),
                                            np.array([2,2,4,4,4,4]))
        self.assertEqual(mass(3), mass(60))
        self.assertEqual(target(5) / (mass(5) * unit), (.25 / 2 + .125 / 4) / .75)

    def test_constant_and_no_admission(self):
        self.assertEqual(api.predict({"rank_ok":False}), {})
        s = artificial()
        for row in s["train"]:
            row["y"] = np.zeros(4)
        scores, info = api.forecast(s)
        for key in scores:
            self.assertEqual(info[key]["root_splits"], 0)
            np.testing.assert_array_equal(scores[key], np.zeros(4))

    def test_future_and_maturity(self):
        s = artificial()
        base = api.predict(s)
        s.update(actual=[1., -1.], order=None, scores={"temptation": object()}, lost=[1])
        for name, vec in api.predict(s).items():
            np.testing.assert_array_equal(vec, base[name])
        with self.assertRaisesRegex(ValueError, "WARMUP"):
            api.predict(dict(s, train=s["train"][:-1]))
        for end in (s["day"], "2014-01-02"):
            past = (*s["train"][:-1], dict(s["train"][-1], end=end))
            with self.assertRaisesRegex(ValueError, "MATURITY"):
                api.predict(dict(s, train=past))

    def test_missing_is_not_a_label(self):
        s = artificial()
        s["train"][-1]["y"] = np.array([0., .1, np.nan, -.1])
        with self.assertRaisesRegex(ValueError, "NONFINITE"):
            api.predict(s)
