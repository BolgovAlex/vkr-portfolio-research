"""Синтетические проверки решений на границе расчетов"""

from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r149 import feed


class TestTrim(unittest.TestCase):
    def setUp(self):
        self.row = dict(c=(Q(1, 20), Q(1, 25)), e=Q(9, 10), due=Q(0), remaining=Q(3, 4))
        self.full = feed.point(self.row, (Q(0), Q(2, 25)), 100)

    def test_exact(self):
        k = feed.trim(self.row, self.full, 0)
        self.assertEqual(k["buys"], Q(10, 1001))
        self.assertEqual(k["free"], 0)
        self.assertEqual(k["sells"], Q(19, 20))
        self.assertEqual(k["q"][0], 0)
        self.assertEqual(feed.trim(self.row, self.full, 50)["factor"], 1)

    def test_zero(self):
        r = dict(self.row, e=Q(91, 100))
        self.assertEqual(feed.trim(r, self.full, 0)["factor"], 0)
        full = feed.point(r, (Q(0), Q(0)), 100)
        self.assertEqual(feed.trim(r, full, 0)["factor"], 1)

    def test_boundary(self):
        r = dict(self.row, e=Q(91, 100) - self.full["buys"] * Q(1001, 1000))
        k = feed.trim(r, self.full, 0)
        self.assertEqual((k["factor"], k["free"]), (1, 0))
        self.assertLess(
            feed.trim(dict(r, e=r["e"] + Q(1, 10**18)), self.full, 0)["factor"], 1
        )


if __name__ == "__main__":
    unittest.main()
