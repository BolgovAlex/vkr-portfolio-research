"""Граница с положительной кассой и почти исчерпанным лимитом"""

import sys
import unittest
from math import fsum
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r136.results.sol_4.api import TOL, bounds, package, slippage


def example(gap):
    rate, sale, old = 0.001, 0.1, (0.04,) * 8
    # F = 0,8[1 - t(e + F - сумма c)] - gap
    target = (0.8 * (1 - rate * (sale - fsum(old))) - gap) / (1 + 0.8 * rate)
    return dict(c=old, e=sale, t=rate, weights={"full": (target / 8,) * 8})


class SlippageTest(unittest.TestCase):
    def test_limit_has_small_positive_slack_despite_cash_and_a_real_exit(self):
        s = example(TOL / 2)
        order = package(s, "full")
        self.assertAlmostEqual(order.sales, 0.1)
        result = slippage(s, "full")
        limit = result["joint_limit"]
        self.assertGreater(limit, 0)
        self.assertEqual(limit, result["exposure_limit"])
        self.assertGreater(result["cash_limit"], 0.1)
        self.assertEqual(bounds(order, zero_band=True).joint, 0)
        cash_at_start = 1 - fsum((*s["c"], s["e"]))
        for multiple in (0.5, 1.5):
            shift = limit * multiple
            bought, sold = order.buys * (1 + shift), order.sales * (1 - shift)
            cash = cash_at_start + sold - bought - order.fee_rate * (sold + bought)
            self.assertGreater(cash, 0)
            self.assertEqual(order.stock <= 0.8 * (order.stock + cash), multiple < 1)

    def test_negative_gap_inside_and_outside_tolerance(self):
        self.assertEqual(slippage(example(-TOL / 2), "full")["joint_limit"], 0)
        with self.assertRaisesRegex(ValueError, "SLIPPAGE_INFEASIBLE_AT_MARKS"):
            slippage(example(-2 * TOL), "full")

    def test_no_trade_leaves_all_three_limits_at_one(self):
        s = dict(c=(0.07,), e=0.0, t=0.001, weights={"floor": (0.07,)})
        self.assertEqual(slippage(s, "floor"), {"cash_limit": 1.0, "exposure_limit": 1.0, "joint_limit": 1.0})


if __name__ == "__main__":
    unittest.main()
