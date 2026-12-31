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

    def test_recovered_difference(self):
        # У full и восстановленного equal различается ровно один месяц
        hist = [0.00015] * 205 + [0.0] * 65
        relative = [0.00004] * 205 + [0.0] * 65
        full = [0.00011] * 204 + [0.00013] + [0.0] * 65
        with self.assertRaises(ValueError):
            joint.check_gains(hist, full, relative)

    def test_role_suppressed(self):
        ref = dict(
            arm="full",
            endpoint_status="OK",
            endpoint_log_bp=1.0,
            upper_status="SUPPRESSED",
        )
        with self.assertRaises(ValueError):
            joint.public_ceiling("full", 0.0001, [ref])

    def test_cost_after_trade(self):
        # На потолке 10% даже малая прибавка к расходам меняет допуск
        row = dict(c=(0, 0), fee=joint.feed.FEE * 0.1, g={"hist": 1})
        top = 0.1 * (1 - row["fee"])
        row["goals"] = {"hist": (top, 0), "equal": (0, top)}
        self.assertTrue(joint.over_limit(row, "equal"))


if __name__ == "__main__":
    unittest.main()
