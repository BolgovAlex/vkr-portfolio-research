"""Минимальные проверки общего входа до раздачи"""

from pathlib import Path
import math
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r162 import feed


class TestStress(unittest.TestCase):
    def test_purchase_and_exit(self):
        for f, s in feed.RATES:
            a = s / 10000 + f / 10000 * (1 + s / 10000)
            b = s / 10000 + f / 10000 * (1 - s / 10000)
            buy = feed.point((0,), 0, (0.08,), f, s)
            sell = feed.point((), 0.55, (), f, s)
            self.assertAlmostEqual(buy["A"], 1 / (1 + 0.08 * a), places=13)
            self.assertAlmostEqual(sell["A"], 1 - 0.55 * b, places=13)
            self.assertAlmostEqual(sell["proceeds"] + 0.45, sell["A"], places=13)
        with self.assertRaises(ValueError):
            feed.point((0,), 0, (0.101,), 3, 10)

    def test_missing_and_scale(self):
        self.assertEqual(feed.outcome((0,), [None]), 1)
        with self.assertRaises(ValueError):
            feed.outcome((1e-14,), [None])
        G = feed.outcome((0.08,), [0.25])
        for f, s in feed.RATES:
            A = feed.point((0,), 0, (0.08,), f, s)["A"]
            self.assertAlmostEqual(A * 0.08 * 1.25 / (A * G), 0.10 / G)

    def test_calendar(self):
        def book(z):
            return dict(
                G=1, points={(3, 0): dict(A=1, z=0), (3, 10): dict(A=math.exp(z), z=z)}
            )

        rows = [
            dict(books=dict(H=book(min(z, 0)), M=book(min(-z, 0))))
            for z in (-0.002, 0, 0.003, -0.002)
        ]
        self.assertEqual(feed.calendar(rows, "HM", 3, 10, 1), (0,))
        self.assertEqual(feed.calendar(rows, "HM", 3, 10, 3), (0, 3))
        self.assertEqual(feed.calendar(rows, "HM", 3, 10, 3, exact=True), (0, 1, 3))
        self.assertEqual(feed.calendar(rows, "HM", 3, 10, 2, "high"), (2,))
        self.assertAlmostEqual(feed.gap(rows, "HM", 3, 10, (0, 3)), -0.004)
        with self.assertRaises(ValueError):
            feed.logs(rows, "H", 3, 10, [1, 1])


if __name__ == "__main__":
    unittest.main()
