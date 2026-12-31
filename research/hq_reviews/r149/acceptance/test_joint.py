"""Минимальные проверки границ общей сборки"""

from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint


class Boundaries(unittest.TestCase):
    def test_isolated_sale(self):
        c, e, x = Q(3, 20), Q(2, 5), Q(1, 100)
        row = dict(c=(c,), e=e, due=Q(0), remaining=Q(3, 4))
        q = (1 - 10 * x * c - joint.F * ((1 - x) * c + e)) / ((10 - joint.F) * (1 - x))
        for inc, expected in [(Q(0), True), (Q(1, 10**9), False)]:
            p = joint.feed.point(row, (q + inc,), 0)
            self.assertTrue(min(p["margins"]) >= 0)
            self.assertEqual(joint.at_one_percent(row, p), expected)

    def test_future(self):
        with self.assertRaisesRegex(ValueError, "Исход передан"):
            joint.decision({"r": ()})

    def test_support(self):
        with self.assertRaisesRegex(ValueError, "опора"):
            joint.supported([1] * 4 + [0] * 200, 100)
        self.assertAlmostEqual(joint.supported([1] * 5 + [0] * 5, 100), 50)


if __name__ == "__main__":
    unittest.main()
