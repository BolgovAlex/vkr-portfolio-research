"""Опасный край кассы при недоступных поступлениях"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r137.results.sol_4.api import FEE, TOL, constraints, limits, orders, prepare
from r137.results.sol_4.example import example_input


class SlippageTest(unittest.TestCase):
    def test_exact_delayed_cash_edge_with_forced_sales(self):
        s = example_input()
        args = ("robust", "delayed", "retain")
        order = prepare(s, *args)
        book = orders(s, *args)
        self.assertAlmostEqual(book["buy_total"], 0.05)
        self.assertAlmostEqual(book["sale_total"], 0.299875)
        self.assertAlmostEqual(book["forced_sale"], 0.019875)
        expected = 0.050125 / ((1 + FEE) * 0.05) - 1
        result = limits(s, *args)
        self.assertAlmostEqual(result["cash_limit"], expected, places=14)
        self.assertEqual(result["joint_limit"], result["cash_limit"])
        available = limits(s, "robust", "available", "retain")
        self.assertGreater(available["cash_limit"], available["joint_limit"])
        self.assertEqual(available["joint_limit"], result["exposure_limit"])
        self.assertGreater(available["joint_limit"], result["joint_limit"])
        self.assertAlmostEqual(order.cash_before, (1 + FEE) * (1 + expected) * order.B, places=14)

    def test_positive_tolerance_is_not_extra_price_headroom(self):
        s = example_input()
        args = ("robust", "delayed", "retain")
        order = prepare(s, *args)
        cash = constraints(order, "delayed")[0]
        edge = limits(s, *args)["joint_limit"]
        self.assertAlmostEqual(cash.margin(edge), 0.0, places=16)
        shortage = cash.margin(edge + TOL / (2 * cash.slope))
        self.assertTrue(-TOL <= shortage < 0)
        self.assertLess(cash.margin(edge + 2 * TOL / cash.slope), -TOL)

    def test_no_trades_no_price_sensitivity(self):
        s = {"c": (0.08,), "e": 0.0, "plans": {("full", "delayed"): {"matched": {"v": (0.08,)}}}}
        self.assertEqual(limits(s, "full", "delayed", "matched"), {
            "cash_limit": 1.0, "exposure_limit": 1.0, "joint_limit": 1.0,
        })


if __name__ == "__main__":
    unittest.main()
