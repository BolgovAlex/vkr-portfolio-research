import csv
import json
from pathlib import Path
import unittest
from xml.etree import ElementTree

from static_book import depth_svg, static_books


ROOT = Path(__file__).resolve().parents[5]
PINNED = "research/hq_reviews/r61/results/sol_4/output/limit_distances.csv"


def source(**overrides):
    return {
        "signal": "2020-03-31", "execution": "2020-04-01", "security_id": "SYNTHETIC.CLOSE",
        "symbol": "TEST", "cohort": "OLD", "status": "OK", "close_cents": "100",
        "buy_limit_cents": "102", "buy_unrounded_limit_cents": "205/2",
        "sell_limit_cents": "98", "sell_unrounded_limit_cents": "195/2",
        **overrides,
    }


class AnnualDepthTests(unittest.TestCase):
    def test_pinned_depth_all_dates_and_both_limits(self):
        with (ROOT / PINNED).open(encoding="utf-8", newline="") as stream:
            result = static_books(csv.DictReader(stream))
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(len(result["issues"]), 1)
        self.assertEqual(result["issues"][0]["key"], "2020-11-30/2020-12-01/CUSIP.717081103")
        self.assertEqual(result["issues"][0]["reason"], "SOURCE_MISSING")
        summary = result["summary"]
        self.assertEqual((summary["execution_dates"], summary["keys"], summary["known_keys"]), (12, 490, 489))
        self.assertEqual((summary["comparison_rows"], summary["known_comparisons"]), (2940, 2934))
        self.assertEqual((summary["capacity_differences"], summary["fill_differences"], summary["vwap_differences"]), (0, 0, 0))
        single = result["rows"]["annual_depth.csv"]
        unknown = [row for row in single if row["status"] == "UNKNOWN"]
        self.assertEqual(len(unknown), 6)
        for row in unknown:
            self.assertIsNone(row["close_cents"])
            self.assertIsNone(row["filled_rounded_shares"])
            self.assertIsNone(row["residual_continuous_shares"])
            self.assertIsNone(row["vwap_rounded_cents"])
            self.assertIsNone(row["fill_changed"])
        counts = result["rows"]["annual_depth_summary.csv"]
        self.assertEqual(len(counts), (12 + 1) * 2 * 3)
        annual = {(row["side"], row["first_level_shares"]): row for row in counts if row["scope"] == "ALL"}
        for side, expected_refusals, expected_passes, margin in (("buy", 21, 468, 16), ("sell", 13, 476, 12)):
            for depth, loss in ((5, "11/3"), (25, "2"), (100, "1")):
                row = annual[side, depth]
                self.assertEqual(row["known_keys"], 489)
                self.assertEqual(row["zero_fills"], expected_refusals)
                self.assertEqual(row["partial_fills"], expected_passes if depth == 5 else 0)
                self.assertEqual(row["full_fills"], expected_passes if depth > 5 else 0)
                self.assertEqual(row["min_close_margin_among_pass_cents"], margin)
                self.assertEqual(row["first_level_refusals_after_close_pass"], 0)
                self.assertEqual(row["some_levels_allowed_after_close_pass"], 0)
                self.assertEqual(row["min_mean_loss_to_close_cents"], loss)
                self.assertEqual(row["max_mean_loss_to_close_cents"], loss)
        example = summary["example"]
        self.assertEqual((example["symbol"], example["date"], example["filled_shares"], example["residual_shares"]),
                         ("PEG", "2020-04-01", 75, 25))
        self.assertEqual((example["vwap_cents"], example["deeper_vwap_cents"]), ("12826/3", "4277"))
        self.assertEqual(example["deeper_filled_shares"], 100)
        self.assertEqual(len(example["levels"]), 5)
        self.assertEqual((example["rounded_limit_cents"], example["continuous_limit_cents"]), (4267, "85329/20"))
        json.dumps(result, ensure_ascii=False, allow_nan=False)
        figure = depth_svg(result)
        ElementTree.fromstring(figure)
        self.assertTrue(all(phrase in figure for phrase in ("Остаток 25 акций", "Лимит", "Искусственный стакан")))

    def test_fractional_limit_keeps_same_allowed_integer_levels(self):
        result = static_books([source()])
        self.assertEqual(result["status"], "OK")
        rows = result["rows"]["annual_depth.csv"]
        self.assertEqual(len(rows), 6)
        self.assertTrue(all(not row["limit_capacity_changed"] and not row["vwap_changed"] for row in rows))
        small = {row["side"]: row for row in rows if row["first_level_shares"] == 5}
        self.assertEqual(small["buy"]["capacity_continuous_shares"], 15)
        self.assertEqual(small["sell"]["filled_rounded_shares"], 15)
        self.assertEqual(small["buy"]["residual_rounded_shares"], 85)
        self.assertEqual(small["buy"]["vwap_continuous_cents"], "305/3")
        self.assertEqual(small["sell"]["vwap_continuous_cents"], "295/3")

    def test_nonconforming_limit_and_duplicate_key_stop(self):
        wrong_rounding = static_books([source(sell_limit_cents="97")])
        self.assertEqual(wrong_rounding["status"], "STOP")
        self.assertEqual(wrong_rounding["issues"][0]["reason"], "sell: ROUNDED_LIMIT_CONFLICT")
        duplicate = static_books([source(), source()])
        self.assertEqual(duplicate["status"], "STOP")
        self.assertEqual(duplicate["issues"][0]["reason"], "DUPLICATE_STATIC_KEY")

    def test_no_fill_has_no_price(self):
        result = static_books([source(buy_limit_cents="100", buy_unrounded_limit_cents="201/2")])
        self.assertEqual(result["status"], "OK")
        buy_rows = [row for row in result["rows"]["annual_depth.csv"] if row["side"] == "buy"]
        for row in buy_rows:
            self.assertTrue(row["close_passes"])
            self.assertEqual(row["filled_rounded_shares"], 0)
            self.assertEqual(row["residual_continuous_shares"], 100)
            self.assertIsNone(row["vwap_rounded_cents"])


if __name__ == "__main__":
    unittest.main()
