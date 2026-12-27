"""Авторские проверки точной границы и раздельной стоимости"""

import csv
import json
from pathlib import Path
import unittest
from xml.etree import ElementTree

from depth import depth_analysis, depth_svg


def order(model, issue, quantity, fill, margin, *, close=1_000):
    direction = 1 if quantity > 0 else -1
    return {
        "model": model, "signal": "2020-03-31", "date": "2020-04-01", "security_id": issue,
        "order": quantity, "fill": fill, "close_cents": close, "limit_cents": close + direction * margin,
        "fee_micro": 3 * close * abs(fill),
    }


class ArtificialDepthTests(unittest.TestCase):
    def test_exact_limit_inclusion_and_signed_fee_adjustment(self):
        result = depth_analysis([
            order("B", "BUY", 3, 3, 1),
            order("H", "SELL", -3, -3, 1),
            order("M", "REJECT", 8, 0, -1),
        ])
        self.assertEqual(result["summary"]["minimum_common_depth"], 3)
        scores = result["rows"]["depth_book_curve.csv"]
        buy = next(row for row in scores if row["depth"] == 3 and row["model"] == "B")
        sell = next(row for row in scores if row["depth"] == 3 and row["model"] == "H")
        rejected = next(row for row in scores if row["depth"] == 3 and row["model"] == "M")
        self.assertEqual((buy["buy_slippage_cents"], sell["sell_slippage_cents"]), (3, 3))
        self.assertEqual((buy["additional_cost_micro"], sell["additional_cost_micro"]), (30_009, 29_991))
        self.assertEqual((rejected["shortfall_vs_recorded_shares"], rejected["unfilled_vs_submission_shares"]), (0, 8))
        points = {row["depth"]: row for row in result["rows"]["depth_pair_curve.csv"] if row["pair"] == "B-H"}
        self.assertIsNone(points[2]["cash_gap_adjustment_micro"])
        self.assertEqual(points[3]["cash_gap_adjustment_micro"], -18)

    def test_matching_partial_fill_requires_exactly_one_depth(self):
        result = depth_analysis([order("B", "TWO_LEVELS", 20, 6, 2)])
        bound = result["summary"]["by_scope"]["B"]
        self.assertEqual((bound["min_matching_depth"], bound["max_matching_depth"]), (2, 2))
        points = {row["depth"]: row for row in result["rows"]["depth_book_curve.csv"] if row["model"] == "B"}
        self.assertEqual([points[d]["filled_shares"] for d in (1, 2, 3)], [3, 6, 9])
        self.assertEqual([points[d]["comparable"] for d in (1, 2, 3)], [False, True, False])

    def test_total_cannot_mask_opposite_quantity_errors(self):
        result = depth_analysis([order("B", "A", 5, 5, 1), order("B", "Z", 5, 1, 1)])
        scope = result["summary"]["by_scope"]["B"]
        self.assertEqual(scope["reason"], "DISJOINT_MATCHING_INTERVALS")
        self.assertEqual(result["issues"], [{
            "key": "2020-04-01/B/Z",
            "reason": "DISJOINT_MATCHING_INTERVALS",
        }])
        row = next(row for row in result["rows"]["depth_book_curve.csv"] if row["depth"] == 3 and row["model"] == "B")
        self.assertEqual((row["recorded_filled_shares"], row["filled_shares"]), (6, 6))
        self.assertEqual((row["shortfall_vs_recorded_shares"], row["extra_vs_recorded_shares"]), (2, 2))
        self.assertFalse(row["comparable"])
        self.assertIsNone(row["cash_value_adjustment_micro"])

    def test_full_quantity_outside_grid_is_stop(self):
        result = depth_analysis([order("B", "AT_MAX_PLUS_ONE", 1_501, 1_501, 10)])
        bound, = result["rows"]["depth_order_bounds.csv"]
        self.assertEqual(bound["required_depth_before_grid_cap"], 101)
        self.assertIsNone(result["summary"]["minimum_common_depth"])
        self.assertEqual(result["issues"][0]["reason"], "REQUIRED_DEPTH_ABOVE_100")


class PinnedDepthTest(unittest.TestCase):
    def test_four_month_snapshot(self):
        path = Path(__file__).resolve().parents[2] / "fixed/orders.csv"
        with path.open(newline="") as stream:
            orders = list(csv.DictReader(stream))
        for row in orders:
            for field in ("order", "fill", "close_cents", "limit_cents", "fee_micro"):
                row[field] = int(row[field])
        result = depth_analysis(orders)
        summary = result["summary"]
        self.assertEqual(result["status"], "OK")
        self.assertEqual(summary["minimum_common_depth"], 22)
        self.assertEqual(
            {key: value["min_matching_depth"] for key, value in summary["by_scope"].items()},
            {"B": 22, "H": 14, "M": 14, "B-H": 22, "H-M": 14, "B-M": 22, "ALL": 22},
        )
        self.assertEqual(summary["by_scope"]["ALL"]["lower_witness"], "2020-04-01/B/CUSIP.278642103")
        example = {
            (row["model"], row["depth"]): row for row in result["rows"]["depth_example.csv"]
        }
        self.assertEqual((example["B", 21]["filled_shares"], example["B", 22]["filled_shares"]), (315, 318))
        self.assertEqual(example["B", 22]["additional_cost_micro"], 11_503_450)
        self.assertEqual(example["B", 22]["vwap_cents"], "458177/159")
        self.assertEqual(example["B", 14]["shortfall_vs_recorded_shares"], 108)
        self.assertEqual((example["H", 4]["filled_shares"], example["M", 4]["filled_shares"]), (52, 57))
        json.dumps(result, allow_nan=False)
        image = ElementTree.fromstring(depth_svg(result))
        self.assertEqual(next(iter(image)).text, "EU, CUSIP.278642103, 1 апреля 2020 года")


if __name__ == "__main__":
    unittest.main()
