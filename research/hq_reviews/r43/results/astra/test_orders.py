"""Искусственные ситуации без рыночных данных"""
from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from model import BOOKS, Book, Experiment, feasible, interval, strict_order, totals

K, J = ("x", "BUY"), ("y", "SELL")
LIMITS = dict.fromkeys(BOOKS, Book(Q(10), Q(2), Q(1)))


def loss(h=0, b=0, m=0):
    return {"H": Q(h), "B": Q(b), "M": Q(m)}


def band(m, x):
    score = {"B": 103, "H": 102, "M": 101}[m] - x
    return score, score


class Tests(unittest.TestCase):
    def test_incompatible_witnesses(self):
        # H выше B при глубине 0, B выше M при глубине 1, но HBM нет ни на одной
        exp = Experiment({K: {0: loss(b=3), 1: loss()}}, LIMITS, band)
        self.assertEqual(exp.try_vector({K: 0}), "HMB")
        self.assertEqual(exp.try_vector({K: 1}), "BHM")
        self.assertNotIn("HBM", exp.found)
        self.assertIn("HBM", exp.pending())
        self.assertNotIn("HBM", exp.blocked)

    def test_third_budget(self):
        grid = {K: {0: loss(b=3, m=11), 1: loss()}}
        self.assertTrue(feasible(LIMITS, grid[K][0], "BH"))
        exp = Experiment(grid, LIMITS, band)
        self.assertIsNone(exp.try_vector({K: 0}))
        self.assertFalse(exp.found)

    def test_tie_unknown_and_rounding(self):
        exp = Experiment({K: {0: loss(b=1)}}, LIMITS, band)
        self.assertIsNone(exp.try_vector({K: 0}))
        self.assertIsNone(strict_order({"B": (1, 2), "H": (2, 3), "M": (4, 5)}))
        self.assertIsNone(strict_order({"B": None, "H": (2, 3), "M": (4, 5)}))
        with self.assertRaisesRegex(ValueError, "strict"):
            interval("tie", "B", "H", (1, 2), (1, 2))

    def test_combined_budget(self):
        grid = {K: {0: loss(h=6), 1: loss()}, J: {0: loss(h=5), 1: loss()}}
        exp = Experiment(grid, LIMITS, band)
        self.assertEqual(exp.try_vector({K: 0, J: 1}), "BMH")
        self.assertIsNone(exp.try_vector({K: 0, J: 0}))
        self.assertEqual(totals(grid, {K: 0, J: 0})["H"], 11)

    def test_caps_and_norms(self):
        self.assertTrue(feasible(LIMITS, loss(10, 10, 10)))
        for book in (Book(Q(10), Q(-1), Q(2)), Book(Q(10), Q(1), Q(-1))):
            self.assertFalse(feasible({**LIMITS, "M": book}, loss(m=10)))

    def test_partial_or_wrong_depth(self):
        for v in ({}, {K: 1}, {K: True}, {K: 0, J: 0}):
            with self.assertRaises(ValueError):
                totals({K: {0: loss()}}, v)

    def test_exclusion_requires_strictness(self):
        exp = Experiment({}, {**LIMITS, "B": Book(Q(1), Q(0), Q(0))}, band)
        exp.exclude("B", "H")
        self.assertFalse(exp.blocked)
        exp.exclude("B", "M")
        self.assertEqual(set(exp.blocked), {"MHB", "MBH", "HMB"})

    def test_two_issues(self):
        grid = {K: {0: loss(b=5), 1: loss()}, J: {0: loss(h=2), 1: loss()}}
        exp = Experiment(grid, LIMITS, band)
        self.assertEqual(exp.two_issues(), 1)
        self.assertEqual(exp.found["MHB"][0], {K: 0, J: 0})
        self.assertIn("MBH", exp.pending())


if __name__ == "__main__":
    unittest.main(verbosity=2)
