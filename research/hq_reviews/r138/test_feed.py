"""Синтетический контроль свободных денег и строгих границ"""

from fractions import Fraction as F
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r138 import feed


class TestReserve(unittest.TestCase):
    def test_only_old_cash(self):
        c = (0.08, 0)
        w = (0.08, 0.08)
        r = feed.simple(c, 0.9, w, exact=True)
        self.assertEqual(r["v"], (F(8, 100), F(2, 100) * F(1000, 1001) ** 2))
        p = feed.plans(c, 0.9, w)
        self.assertAlmostEqual(p["simple"]["F"], float(sum(r["v"])))
        self.assertGreater(p["simple"]["F"], p["radial"]["F"])

    def test_no_cash(self):
        self.assertEqual(feed.simple((0,), 1, (0.08,), exact=True)["v"], (0,))
        self.assertEqual(feed.simple((), 0, (), exact=True)["v"], ())
        with self.assertRaises(ValueError):
            feed.simple((0.2,), 0.80000000001, (0,), exact=True)

    def test_cap(self):
        r = feed.simple((0.1,) * 9, 0, (0.1,) * 9, exact=True)
        self.assertEqual(sum(r["v"]), F(4, 5) * r["A0"])
        self.assertTrue(all(x <= r["A0"] / 10 for x in r["v"]))


if __name__ == "__main__":
    unittest.main()
