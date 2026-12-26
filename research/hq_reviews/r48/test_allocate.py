"""Граничные примеры распределения кассы на искусственных заявках"""
from fractions import Fraction
from itertools import permutations
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from allocate import allocate

U = 10003
ROWS = (("B", 2, 4), ("A", 2, 2), ("C", 1, 3))


class Allocation(unittest.TestCase):
    def test_equal_fractions(self):
        for rows in permutations(ROWS):
            self.assertEqual(allocate(4*U, rows, "REMAINDER"), {"A": 1, "B": 0, "C": 0})

    def test_skip(self):
        self.assertEqual(allocate(2*U, (("A", 2, 3), ("B", 1, 2)), "REMAINDER"),
                         {"A": 0, "B": 1})

    def test_threshold(self):
        rows = (("A", 1, 2),)
        for rule in ("FLOOR", "REMAINDER"):
            self.assertEqual(allocate(2*U, rows, rule), {"A": 1})
            self.assertEqual(allocate(2*U-1, rows, rule), {"A": 0})
            self.assertEqual(allocate(0, rows, rule), {"A": 0})

    def test_fraction(self):
        for n in range(110):
            cash = Fraction(n*U, 7)
            a = allocate(cash, ROWS, "FLOOR")
            b = allocate(cash, ROWS, "REMAINDER")
            self.assertLessEqual(sum(b[s] * p * U for s, _, p in ROWS), cash)
            for s, q, _ in ROWS:
                self.assertEqual(a[s], min(q, cash*q // (15*U)))
                self.assertIn(b[s], (a[s], a[s]+1))
                self.assertLessEqual(b[s], q)

    def test_stop(self):
        for cash, rows in ((-1, ROWS), (0, ()), (2, ROWS*2)):
            with self.assertRaises(ValueError):
                allocate(cash, rows, "FLOOR")


if __name__ == "__main__":
    unittest.main()
