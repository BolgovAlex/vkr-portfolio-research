"""Синтетические проверки состава, комиссий, календаря и времени решения"""

from math import log1p
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r152 import feed


class TestGrowth(unittest.TestCase):
    def test_loss(self):
        self.assertEqual(feed.loss(0), 0)
        self.assertAlmostEqual(feed.loss(1e-12) / 1e-24, 0.5, places=11)
        self.assertGreater(feed.loss(-0.2), feed.loss(0.2))
        with self.assertRaises(ValueError):
            feed.score(0, 0)
        with self.assertRaises(ValueError):
            feed.loss(-1)

    def test_joint(self):
        q = (0.1, 0.1)
        paths = [(0.2, -0.2), (-0.2, 0.2)]
        self.assertEqual(feed.forecast(q, paths)["v"], 0)
        paths = [(0.2, 0.2), (-0.2, -0.2)]
        pred = feed.forecast(q, paths)
        self.assertAlmostEqual(pred["mu"] - pred["v"], (log1p(0.04) + log1p(-0.04)) / 2)

    def test_cost(self):
        p = feed.point((0.0,) * 8, 0, (0.1,) * 8)
        self.assertAlmostEqual(p["A"], 1 / 1.0008)
        p = feed.point((), 0.5, (), 10, 100)
        self.assertAlmostEqual(p["sales"], 0.5)
        self.assertAlmostEqual(p["A"], 1 - 0.005 - 0.001 * 0.495)

    def test_separate_inputs(self):
        stats = {
            k: {"H": dict(mu=0.01, v=0.001), "B": dict(mu=0.5, v=0.002)}
            for k in feed.SIZES
        }
        points = {k: dict(A=1) for k in feed.SIZES}
        stats["E"]["B"]["mu"] = 100
        self.assertEqual(feed.choose(stats, points, "B"), "HALF")
        stats["E"]["B"]["v"] = 0.001
        self.assertEqual(feed.choose(stats, points, "B"), "E")
        self.assertEqual(feed.choose(stats, points, "H"), "HALF")

    def test_calendar(self):
        idx = np.array([[0, 1, 1], [0, 2, 2]])
        with (
            patch.object(feed, "DAYS", ("a", "b", "c", "d")),
            patch.object(feed, "block_indices", return_value=idx),
        ):
            r = feed.interval([1.0, None, 4.0])
            self.assertEqual(r["n"], 2)
            self.assertAlmostEqual(r["mean"], 2.5)
            self.assertAlmostEqual(r["low"], 1.05)
            self.assertAlmostEqual(r["high"], 2.95)
            with self.assertRaises(ValueError):
                feed.interval([None, None, 1.0])

    def test_clock(self):
        s = dict(
            job=dict(ready=False, day="a", end="b"),
            nodes=None,
            books={k: dict(x=(), c=(), fee=0, e=0) for k in ("H", "B", "M", "E")},
        )
        order = []
        start = feed.signal

        def decide(row):
            x = start(row)
            order.append(x["choice"])
            return x

        def events(*args, **kwargs):
            yield "signal", s
            self.assertEqual(order, [{"H": "HALF", "B": "HALF"}])
            yield (
                "close",
                dict(
                    day="a",
                    end="b",
                    actual=(),
                    books={k: {"multiplier": 1} for k in s["books"]},
                ),
            )

        with (
            patch.object(feed.previous, "events", events),
            patch.object(feed, "DAYS", ("a", "b")),
            patch.object(feed, "signal", decide),
        ):
            [r] = feed.walk(None)
            self.assertFalse(r["ready"])
            self.assertEqual(r["y"]["E"], 0)


if __name__ == "__main__":
    unittest.main()
