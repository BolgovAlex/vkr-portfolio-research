"""Авторские проверки порогов, объемов и границы использования архива"""

import csv
import json
import unittest
from fractions import Fraction as F
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from r99_sol4_analysis import depth_row
from r99_sol4_inputs import Order, frontier, point_status, read
from r99_sol4_math import Ladder, level_sum
from run import calculate, run

ROOT = Path(__file__).resolve().parents[5]


class ExactTest(unittest.TestCase):
    def test_level_sum_handles_whole_and_remainder(self):
        for n, k in ((1, 1), (12, 4), (13, 4), (32, 1), (199, 101)):
            self.assertEqual(level_sum(n, k), sum(i // k for i in range(n)))

    def test_three_thresholds_at_archive_style_buy(self):
        l = Ladder(6511, 161, 1, 6667)
        t = l.thresholds()
        self.assertEqual((t.average, t.worst, t.first), (66, 131, 10483))
        self.assertEqual(l.at(65).covered, 0)
        self.assertEqual(l.at(66).covered, 157)
        self.assertIsNone(l.at(66).price_micro)
        self.assertEqual(l.at(131).covered, 161)
        previous_levels = l.at(t.first - 1).full_levels
        assert previous_levels is not None
        self.assertGreater(previous_levels, 1)
        self.assertEqual(l.at(t.first).full_levels, 1)

    def test_sell_average_also_requires_positive_last_price(self):
        l = Ladder(101, 201, -1, 1)
        self.assertEqual(l.capacity(2), 1)
        self.assertEqual(level_sum(l.units, 1), l.units * l.gap)
        self.assertLess(l.close - (l.units - 1), 0)
        self.assertEqual(l.thresholds().average, 3)
        self.assertEqual(l.thresholds().worst, 3)
        self.assertEqual(l.at(3).covered, 201)

    def test_buy_and_sell_fee_changes_have_opposite_signs(self):
        buy, sale = Ladder(1000, 5, 1, 1002), Ladder(1000, 5, -1, 998)
        for l, fee in ((buy, 12), (sale, -12)):
            out = l.at(20)
            self.assertEqual((out.capacity, out.covered, out.full_levels), (2, 5, 3))
            self.assertEqual((out.price_micro, out.fee_delta_micro, out.total_micro), (40_000, fee, 40_000 + fee))
            self.assertEqual(l.at(19).covered, 3)
            self.assertIsNone(l.at(19).total_micro)
        self.assertIsNone(buy.at(0).full_levels)

    def test_exact_limit_touch_and_zero_cost(self):
        l = Ladder(1000, 10, 1, 1000)
        self.assertEqual(l.thresholds().worst, l.thresholds().average)
        self.assertEqual(l.thresholds().worst, 100)
        self.assertEqual(l.at(99).covered, 9)
        self.assertEqual(l.at(100).total_micro, 0)

    def test_cents_of_depth_conversion_includes_exact_boundary(self):
        for close, units in ((18167, 1), (6511, 161), (1000, 20)):
            l = Ladder(close, units, 1, close + 2)
            cap = l.thresholds().first
            self.assertGreaterEqual(l.capacity(cap), units)
            self.assertLess(l.capacity(cap - 1), units)

    def test_empty_positive_nominal_is_unknown_and_never_charged(self):
        order = Order("2020-01-31", "2020-02-03", "TEST", 5, 1002, Ladder(1000, 5, 1, 1002))
        row = depth_row({}, "B", "BUY", 0, [order])
        self.assertEqual((row["status"], row["blocked"], row["short_shares"]), ("FAIL", 1, 5))
        self.assertEqual((row["full_nominal_micro"], row["realized_price_bp"], row["full_extra_micro"]), (0, "", None))
        unknown_depth = depth_row({}, "B", "BUY", None, [order])
        self.assertEqual((unknown_depth["status"], unknown_depth["reason"]), ("UNKNOWN", "MISSING_SIDE_DEPTH"))
        self.assertNotIn("short_shares", unknown_depth)

    def test_missing_frontier_y_is_unknown_not_zero(self):
        rows = {("2019", "0"): {"x_lo": "0", "x_hi": "10", "u": "10", "status": "PASS", "y_min": ""}}
        parsed = frontier(rows, "2019")
        self.assertEqual(point_status(parsed, 10, 10), ("UNKNOWN", "FRONTIER_UNKNOWN"))
        rows["2019", "0"]["y_min"] = "0"
        self.assertEqual(point_status(frontier(rows, "2019"), 0, 0), ("PASS", ""))


class PinnedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables, cls.stats = calculate(ROOT)

    def test_contract_coverage_and_no_transferred_price(self):
        self.assertEqual(self.stats["status"], "OK")
        self.assertEqual(self.stats["level_statuses"], {"OK": 1387, "UNKNOWN": 25})
        self.assertEqual(len(self.tables["levels"]), 1412)
        self.assertEqual(len(self.tables["depth"]), 180)
        unknown = [row for row in self.tables["levels"] if row["status"] == "UNKNOWN"]
        self.assertTrue(all(row["first_usd"] is None and row["price_cents"] is None for row in unknown))
        self.assertEqual(sum(r["side"] == "BUY" for r in unknown), 22)

    def test_maximum_false_pass_example(self):
        self.assertEqual(self.stats["average_false_pass"], 64)
        row = self.stats["largest_depth_gap"]
        self.assertEqual((row["depth_gap_usd"], row["average_usd"], row["worst_usd"], row["first_usd"]), (65, 66, 131, 10483))
        self.assertEqual((row["average_cents"], row["last_cents"], row["limit_cents"]), ("6591", 6671, 6667))
        self.assertEqual(F(row["limit_breach_bp"]), F(40000, 6511))
        self.assertEqual(F(row["last_minus_average_bp"]), F(800000, 6511))
        self.assertEqual(row["short_at_average"], 4)

    def test_shortage_counts_and_full_subset_bps(self):
        for row in self.tables["depth"]:
            self.assertEqual(row["recorded"], row["full"] + row["partial"] + row["blocked"])
            self.assertEqual(row["short_shares"], row["recorded_shares"] - row["covered_shares"])
            if row["full"]:
                self.assertEqual(F(row["realized_price_bp"]), F(10000 * row["full_price_micro"], row["full_nominal_micro"]))
                self.assertEqual(row["full_extra_micro"], row["full_price_micro"] + row["full_fee_delta_micro"])
            else:
                self.assertIsNone(row["full_extra_micro"])
        row = next(r for r in self.tables["depth"]
                   if (r["year"], r["case"], r["model"], r["side"]) == ("2020", "D100", "B", "BUY"))
        self.assertEqual((row["recorded"], row["full"], row["blocked"], row["short_shares"]), (76, 42, 34, 1154))
        self.assertEqual((row["full_nominal_micro"], row["full_price_micro"]), (266032840000, 2254800000))

    def test_annual_outputs_only_on_admitted_points_and_duplicate_cases(self):
        annual = self.tables["annual_points"]
        self.assertEqual(self.stats["point_statuses"], {"FAIL": 13, "PASS": 17})
        self.assertTrue(all("b_nav_micro" not in row for row in annual if row["frontier_status"] != "PASS"))
        full = next(r for r in annual if (r["year"], r["case"]) == ("2020", "FULL"))
        left, bottom = (next(r for r in annual if (r["year"], r["case"]) == ("2020", case)) for case in ("LEFT", "BOTTOM"))
        self.assertEqual((full["ranking"], full["b_extra_micro"], full["b_nav_micro"]), ("B>H>M", 0, 119590087005))
        self.assertEqual({k: v for k, v in left.items() if k != "case"}, {k: v for k, v in bottom.items() if k != "case"})
        below = {r["year"]: (r["short_shares"], r["annual_status"]) for r in self.tables["points_summary"] if r["case"] == "BELOW"}
        self.assertEqual(below, {"2019": (0, "FAIL"), "2020": (12, "FAIL"), "2021": (0, "FAIL")})

    def test_missing_y_preserves_buy_diagnostic_without_annual_values(self):
        def changed(root, name):
            rows = read(root, name)
            if name == "points":
                rows["2019", "EQUAL"]["y"] = ""
            return rows

        with patch("run.read", side_effect=changed):
            tables, stats = calculate(ROOT)
        sides = [r for r in tables["depth"] if (r["year"], r["case"], r["model"]) == ("2019", "EQUAL", "H")]
        self.assertEqual([(r["side"], r["status"]) for r in sides], [("BUY", "PASS"), ("SELL", "UNKNOWN")])
        self.assertGreater(sides[0]["full"], 0)
        self.assertNotIn("full", sides[1])
        annual = next(r for r in tables["annual_points"] if (r["year"], r["case"]) == ("2019", "EQUAL"))
        self.assertEqual((annual["status"], stats["status"]), ("UNKNOWN", "PARTIAL"))
        self.assertNotIn("h_nav_micro", annual)

    def test_cross_book_price_disagreement_blocks_only_joint_comparison(self):
        def changed(root, name):
            rows = read(root, name)
            if name == "orders":
                row = rows["2019", "H", "2018-12-31", "CUSIP.15189T107"]
                row["price_cents"] = "2801"
            return rows

        with patch("run.read", side_effect=changed):
            tables, stats = calculate(ROOT)
        self.assertEqual(stats["cross_price_issues"]["2019"]["status"], "STOP")
        annual = [r for r in tables["annual_points"] if r["case"] == "FULL"]
        self.assertEqual([r["status"] for r in annual], ["STOP", "PASS", "PASS"])
        local = next(r for r in tables["depth"] if (r["year"], r["case"], r["model"], r["side"]) == ("2019", "FULL", "H", "BUY"))
        self.assertEqual((local["status"], local["scope"]), ("PASS", "ORDER_REQUIREMENTS"))

    def test_missing_own_recorded_price_blocks_affected_book_only(self):
        def changed(root, name):
            rows = read(root, name)
            if name == "orders":
                rows["2019", "H", "2018-12-31", "CUSIP.15189T107"]["price_cents"] = ""
            return rows

        with patch("run.read", side_effect=changed):
            output, stats = calculate(ROOT)
        self.assertEqual(stats["book_issues"]["2019/H"], {"status": "UNKNOWN", "reason": "MISSING_PRICE_CENTS"})
        self.assertNotIn("2019/B", stats["book_issues"])
        r = next(row for row in output["levels"] if (row["model"], row["signal"], row["security_id"]) ==
                 ("H", "2018-12-31", "CUSIP.15189T107"))
        self.assertEqual(r["status"], "UNKNOWN")
        self.assertNotIn("average_usd", r)

    def test_cli_writes_exact_tables_with_required_header(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "result"
            run(ROOT, out)
            self.assertEqual(len(list(out.iterdir())), 8)
            with (out / "depth.csv").open(newline="", encoding="utf-8") as file:
                reader = csv.DictReader(file)
                self.assertEqual((reader.fieldnames or [])[:11],
                                 ["year", "case", "model", "side", "recorded", "missing", "multi", "full", "partial", "blocked", "short_shares"])
            diagnostics = json.loads((out / "summary.json").read_text())
            self.assertEqual(diagnostics["actual_depth"], "UNKNOWN")
            self.assertEqual(diagnostics["market_admission"], "STOP")


if __name__ == "__main__":
    unittest.main()
