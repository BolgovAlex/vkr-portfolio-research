"""Авторские проверки общего номинала, отказов и несовместимой цены"""

from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r193.results.sol_4.api import overlap, study


def book():
    start = date(2017, 3, 31)
    return {
        "signals": [
            {
                "signal": (start + timedelta(days=2 * i)).isoformat(),
                "execution": (start + timedelta(days=2 * i + 1)).isoformat(),
                "orders": {},
                "fills": {},
            }
            for i in range(25)
        ],
    }


def order(account, index, key, quantity, price, filled=True):
    row = account["signals"][index]
    px = D(price)
    row["orders"][key] = (quantity, px)
    if filled:
        row["fills"][key] = (quantity, px, abs(quantity) * px * D("0.001"))


class OverlapTests(unittest.TestCase):
    def test_exact_threshold_and_no_mutation(self):
        left, right = book(), book()
        order(left, 0, "X", 21, "10.00")
        order(right, 0, "X", 19, "10.00")
        snapshot = deepcopy((left, right))
        result = overlap(left, right)
        self.assertEqual((left, right), snapshot)
        self.assertEqual(result["status"], "PASS")
        self.assertTrue(result["threshold_pass"])
        self.assertEqual(D(result["overlap_ratio"]), D("0.95"))
        self.assertEqual(D(result["common_usd"]), D("190"))
        self.assertFalse(result["rows"][0]["same_fills"])

    def test_opposite_directions_and_unfilled_other_order(self):
        left, right = book(), book()
        for key, quantity, price in (("A", 3, 10), ("B", 2, 20), ("C", 2, 30), ("D", -1, 4)):
            order(left, 0, key, quantity, price)
        order(right, 0, "A", -2, 10)
        order(right, 0, "B", 1, 20)
        order(right, 0, "C", 2, 35, filled=False)
        result = overlap(left, right)
        self.assertEqual(D(result["common_usd"]), D(20))
        split = {k: D(v) for k, v in result["unmatched_by_reason_usd"].items()}
        self.assertEqual(split, {
            "different_quantity": D(20), "opposite_direction": D(50),
            "other_order_unfilled": D(60), "one_sided_order": D(4), "order_unknown": D(0),
        })
        self.assertEqual(D(result["refusals_right"]["limit_usd"]), D(70))

    def test_equality_can_change_both_ways_after_submitting(self):
        left, right = book(), book()
        order(left, 0, "X", 2, 5)
        order(right, 0, "X", 2, 5, filled=False)
        order(left, 1, "X", 1, 5)
        order(right, 1, "X", 1, 5)
        order(right, 1, "Y", 1, 3, filled=False)
        result = overlap(left, right)
        self.assertEqual(result["package_transitions"]["same_to_different"], 1)
        self.assertEqual(result["package_transitions"]["different_to_same"], 1)
        self.assertEqual((result["same_orders"], result["same_fills"]), (24, 24))

    def test_conflicting_model_prices_stop_even_with_opposite_directions(self):
        left, right = book(), book()
        order(left, 0, "X", 1, "10.00")
        order(right, 0, "X", -1, "10.01")
        with self.assertRaisesRegex(ValueError, "^STOP$"):
            overlap(left, right)

    def test_zero_and_missing_fills_are_distinct(self):
        left, right = book(), book()
        result = overlap(left, right)
        self.assertEqual((result["status"], result["same_orders"], result["same_fills"]), ("UNKNOWN", 25, 25))
        self.assertIsNone(result["threshold_pass"])
        self.assertEqual(D(result["notional_left_usd"]), D(0))
        left["signals"][0].pop("fills")
        result = overlap(left, right)
        self.assertIsNone(result["notional_left_usd"])
        self.assertIsNone(result["same_fills"])
        self.assertEqual(result["same_orders"], 25)
        self.assertEqual(D(result["notional_right_usd"]), D(0))

    def test_saved_panel(self):
        evaluation = study()
        main = evaluation["M1"]
        self.assertEqual((main["same_orders"], main["same_fills"]), (3, 3))
        self.assertEqual(D(main["common_usd"]), D("1425753.80"))
        self.assertEqual(D(main["overlap_ratio"]).quantize(D("0.00000001")), D("0.99530036"))
        self.assertEqual(main["package_transitions"]["same_to_different"], 0)
        self.assertEqual(main["package_transitions"]["different_to_same"], 0)
        self.assertEqual(main["largest_total_difference"]["execution"], "2018-12-03")
        for control in ("M3", "M10"):
            result = evaluation[control]
            self.assertFalse(result["threshold_pass"])
            self.assertEqual(result["refusals_right"]["sell_count"], 18)
            self.assertNotEqual(D(result["unmatched_by_reason_usd"]["opposite_direction"]), 0)


if __name__ == "__main__":
    unittest.main()
