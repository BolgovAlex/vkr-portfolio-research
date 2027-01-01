"""Синтетические проверки кассы одного владельца"""

import sys
import unittest
from fractions import Fraction as Q
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r167 import feed


class Checks(unittest.TestCase):
    def test_partial(self):
        a = feed.book(1000, (Q(".1"),), (0,), 0)
        b = feed.book(1000, (0,), (Q(".09"),), 0)
        p = feed.merge(a, b)
        self.assertEqual(
            (p["X"], p["P"], p["S"], p["saving"], p["K"]), (45, 0, 5, Q(".027"), 0)
        )
        g = feed.gaps(a, b, p, 1)
        self.assertEqual(g["POOL"] - g["LOCK"], p["saving"])
        self.assertEqual(g["LOCK"], g["NET"])
        other = feed.merge(a, b, Q(1, 4), p["saving"])
        self.assertEqual(other["X"], 25)
        self.assertEqual(other["K"], p["saving"])

    def test_exit(self):
        a = feed.book(1000, (0,), (0,), Q(".1"))
        b = feed.book(1000, (0,), (Q(".09"),), 0)
        p = feed.merge(a, b)
        self.assertEqual((p["X"], p["P"], p["S"]), (0, 45, 50))

    def test_funding(self):
        a = feed.book(1000, (Q(".97"), 0), (0, Q(".09")), 0)
        b = feed.book(1000, (0, Q(".97")), (Q(".09"), 0), 0)
        p = feed.merge(a, b)
        g = feed.gaps(a, b, p, 0)
        self.assertGreater(g["POOL"], feed.EPS)
        self.assertLessEqual(g["LOCK"], feed.EPS)
        self.assertEqual(p["X"], 90)

    def test_previous_only(self):
        a = feed.book(1000, (Q(".911"), 0), (0, Q(".09")), 0)
        g = feed.gaps(a, a, feed.merge(a, a, saved=2), 0)
        self.assertEqual(g["POOL"], g["LOCK"])
        self.assertGreater(g["LOCK"], feed.EPS)
        self.assertLess(g["NET"], 0)
        self.assertRaises(ValueError, feed.book, 1000, (0,), (Q(".1"),), 0)
        self.assertRaises(ValueError, feed.merge, a, a, Q(1, 2), -1)


if __name__ == "__main__":
    unittest.main()
