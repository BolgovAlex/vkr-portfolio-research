"""Проверки сводки без частного потока"""

import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r133.results.sol_4 import run
from test_purchase import BOOK_DAY, attempt, setup


class ReportTest(unittest.TestCase):
    def test_partitions_are_disjoint_at_all_stages(self):
        result = attempt(setup(), (0.35, 0.2))
        buckets, assigned, _ = run.money_buckets(result["private"])
        self.assertEqual(assigned, 55)
        self.assertEqual(tuple(buckets.values()), (20, 0, 5, 30, 0))

        inputs = setup()
        for row in inputs[3]["nominal"]:
            if row["anchor"] == inputs[0]["end"]:
                row["price"] = 20
        buckets, assigned, _ = run.money_buckets(attempt(inputs, (0.31, 0))["private"])
        self.assertEqual(assigned, 31)
        self.assertEqual(tuple(buckets.values()), (0, 0, 1, 0, 30))

    def test_zero_quantity_budget_is_not_counted_as_positive_rounding(self):
        inputs = setup()
        first = inputs[2]["nominal"][0]
        inputs[2]["nominal"].append(first | {"security_id": "TEST_ID_B"})
        buckets, _, _ = run.money_buckets(attempt(inputs, (0.31, 0.04))["private"])
        self.assertEqual(tuple(buckets.values()), (0, 4, 1, 30, 0))

    def test_full_entry_coverage_does_not_imply_all_lots(self):
        result = attempt(setup(), (0.04, 0))
        values = run.purchase_rules(result["public"])
        self.assertTrue(values["priced_all"])
        self.assertFalse(values["all_whole"])
        self.assertFalse(values["transfer_all"])
        self.assertFalse(values["all_three"])
        empty = run.purchase_rules(attempt(setup(), (0, 0))["public"])
        self.assertFalse(any(empty.values()))

    def test_small_money_group_is_combined_with_a_wide_group(self):
        totals = dict(zip(run.BUCKETS, map(Fraction, (40, 4, 6, 50, 0)), strict=True))
        support = dict(zip(run.BUCKETS, (8, 1, 6, 12, 0), strict=True))
        result = run.public_money(totals, support, 100, {"buy_fee": 1, "reserve": 2, "nav": 110}, 12)
        self.assertEqual(result["merged_categories"], ["below_one_share", "nominal_transferred"])
        self.assertEqual(result["target_budget_pct"], {
            "missing_price": 40, "positive_rounding": 6, "nominal_unverified": 0, "merged": 54,
        })

    def test_stopped_stream_preserves_row_order_and_unknown_quantities(self):
        calendar = {(run.feed.FIRST, book): {"ready": "True"} for book in run.feed.BOOKS}
        with (
            patch.object(run.feed, "cuts", return_value=iter(())),
            patch.object(run, "DAYS", (BOOK_DAY,)),
            patch.object(run, "CASES", ()),
        ):
            summary, dates, stops = run.analyze(None, {}, calendar, {})
        self.assertEqual(summary["checks"]["status"], "STOP")
        self.assertEqual(summary["checks"]["cut_stops"], 4)
        self.assertEqual([stop["scope"] for stop in stops], ["CONTINUOUS_STOCK_ACCOUNT"] + ["NOMINAL_CUT"] * 4)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "positions.csv"
            run.write_csv(path, run.POSITIONS, dates)
            wanted = "day,book,positive,missing\n" + "".join(
                f"{BOOK_DAY},{book},UNKNOWN,UNKNOWN\n" for book in run.feed.BOOKS
            )
            self.assertEqual(path.read_bytes(), wanted.encode("utf-8"))


if __name__ == "__main__":
    unittest.main()
