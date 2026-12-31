"""Края общей проверки на вымышленных наблюдениях"""

from pathlib import Path
import sys
import unittest
from math import log

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint


class Integration(unittest.TestCase):
    def test_interior(self):
        rows = [{"g": {"base": 1.0, "hist": x}} for x in (2, 0.5)]
        b = joint.bound(rows, "hist")
        mid = (log(1.5) + log(0.75)) / 2
        self.assertTrue(b["endpoint"] < mid <= b["upper"])

    def test_single_difference(self):
        with self.assertRaises(ValueError):
            joint.support([[0.01] * 6, [0.01] * 5 + [0.02]])

    def test_cost_after_trade(self):
        # На потолке 10% даже малая прибавка к расходам меняет допуск
        row = dict(c=(0, 0), fee=joint.feed.FEE * 0.1, g={"hist": 1})
        top = 0.1 * (1 - row["fee"])
        row["goals"] = {"hist": (top, 0), "equal": (0, top)}
        self.assertTrue(joint.over_limit(row, "equal"))


if __name__ == "__main__":
    unittest.main()
