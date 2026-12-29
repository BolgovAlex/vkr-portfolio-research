"""Авторские проверки однократного выхода, месячного перехода и демо"""

import csv
import json
import re
import unittest
from dataclasses import replace
from fractions import Fraction as F
from math import prod
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from r100_sol4_analysis import close_row
from r100_sol4_inputs import Month, read
from r100_sol4_math import PRACTICAL, START, band, liquidate
from run import collect, run

ROOT = Path(__file__).resolve().parents[5]


class ExactTest(unittest.TestCase):
    def test_fee_uses_reduced_nominal(self):
        out = liquidate(F(10_000_000_000), 10, 3)
        self.assertEqual((out.slip, out.gross, out.fee, out.overstatement),
                         (10_000_000, 9_990_000_000, 2_997_000, 3000))
        self.assertEqual(out.loss, 12_997_000)
        self.assertEqual(out.net, 9_987_003_000)

    def test_fractions_are_preserved_and_joint_zero_rate_is_identity(self):
        stocks = F(100_001)
        out = liquidate(stocks, 10, 3)
        self.assertEqual(out.overstatement, F(300003, 10**7))
        self.assertEqual(out.fee, F(299702997, 10**7))
        self.assertEqual(liquidate(stocks, 0, 0).net, stocks)
        self.assertEqual(liquidate(F(0), 500, 50).loss, 0)
        self.assertEqual(liquidate(stocks, 0, 50).overstatement, 0)

    def test_practical_thresholds_include_equality(self):
        self.assertEqual(band(PRACTICAL), "POSITIVE_THRESHOLD")
        self.assertEqual(band(1 / PRACTICAL), "NEGATIVE_THRESHOLD")
        self.assertEqual(band(PRACTICAL - F(1, 10**48)), "BETWEEN")
        self.assertEqual(band(1 / PRACTICAL + F(1, 10**48)), "BETWEEN")
        self.assertEqual(band(None), "UNKNOWN")

    def test_spendable_cash_is_separate_from_both_valuations(self):
        month = Month("2019-01-31", "2018-12-31", F(1400), F(100), F(200), F(300), F(800), START, 1, 1)
        row = close_row(("2019", "B", 1, 10, 3), month, None)
        self.assertEqual(F(row["value_micro"]) - F(row["cash_if_sales_paid_micro"]), 300)
        self.assertEqual(row["cash_micro"], "100")
        self.assertEqual(row["actual_spendable_cash"], "UNKNOWN")
        self.assertEqual(close_row(("2019", "B", 1, 0, 0), month, None)["value_micro"], "1400")
        partial = close_row(("2019", "B", 1, 10, 3), replace(month, sales=None), None)
        self.assertEqual(partial["value_micro"], row["value_micro"])
        self.assertEqual(partial["cash_if_sales_paid_micro"], "")


class PinnedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables, cls.stats, cls.months = collect(ROOT)

    def test_full_expected_grid_and_reconcile_end(self):
        self.assertEqual(self.stats["status"], "OK")
        self.assertEqual(self.stats["row_counts"], {"close": 3240, "monthly_pairs": 108, "bridge": 9, "bridge_months": 108})
        self.assertEqual(self.stats["year_end_controls"], {"PASS": 270})
        self.assertEqual(self.stats["missing_execution_records"], 25)
        self.assertEqual(len({(r["year"], r["month"], r["model"], r["b"], r["f"]) for r in self.tables["close"]}), 3240)
        for row in self.tables["close"]:
            self.assertEqual(F(row["nav_micro"]) - F(row["value_micro"]), F(row["slip_micro"]) + F(row["fee_micro"]))
            if (row["b"], row["f"]) == (0, 0):
                self.assertEqual(row["nav_micro"], row["value_micro"])

    def test_repeated_error_equals_product_of_first_eleven_monthly_corrections(self):
        for annual in self.tables["bridge"]:
            y, m = annual["year"], annual["model"]
            rows = [r for r in self.tables["bridge_months"] if (r["year"], r["model"]) == (y, m)]
            self.assertEqual([r["month"] for r in rows], list(range(1, 13)))
            self.assertEqual(rows[0]["cumulative_error_bp"], "0.000000000000")
            self.assertEqual(prod(F(r["correction_q"]) for r in rows[:-1]), F(annual["error_ratio_q"]))
            self.assertEqual(prod(F(r["exit_adjacent_step_q"]) for r in rows), F(annual["once_growth_q"]))
            self.assertEqual(prod(F(r["mistaken_step_q"]) for r in rows), F(annual["repeated_growth_q"]))
            self.assertEqual(annual["once_log_bp"], annual["adjacent_log_bp"])
        worst = self.stats["largest_repeated_cost_error"]
        self.assertEqual((worst["year"], worst["model"], worst["error_bp"]), ("2019", "H", "-107.293428688571"))

    def test_pair_change_is_difference_of_two_book_corrections(self):
        row = next(r for r in self.tables["monthly_pairs"] if (r["year"], r["month"], r["pair"]) == ("2020", 12, "B-M"))
        self.assertEqual(row["change_log_bp"], "4.756799608393")
        self.assertEqual(F(row["exit_ratio_q"]) / F(row["mark_ratio_q"]), F(row["correction_ratio_q"]))
        self.assertEqual(self.stats["pair_sign_changes_at_focus"], 0)

    def test_book_cost_example(self):
        close = next(r for r in self.tables["close"] if (r["year"], r["month"], r["model"], r["b"], r["f"]) ==
                     ("2020", 12, "B", 10, 3))
        self.assertEqual(F(close["value_micro"]), F("119523783290.389"))
        self.assertEqual(F(close["fee_micro"]), F("15289084.611"))
        self.assertEqual(F(close["overstatement_micro"]), F("15304.389"))

    def test_blank_stocks_disables_only_dependent_values(self):
        def changed(root, table):
            result = read(root, table)
            if table == "months":
                result["2020", "B", 2]["stocks_micro"] = ""
            return result
        with patch("run.read", side_effect=changed):
            tables, stats, _ = collect(ROOT)
        target = next(r for r in tables["close"] if (r["year"], r["month"], r["model"], r["b"], r["f"]) ==
                      ("2020", 2, "B", 10, 3))
        self.assertEqual((target["status"], target["reason"], target["value_micro"]), ("UNKNOWN", "MISSING_STOCKS", ""))
        self.assertTrue(target["nav_micro"])
        affected = next(r for r in tables["bridge"] if (r["year"], r["model"]) == ("2020", "B"))
        self.assertEqual((affected["status"], affected["repeated_log_bp"], affected["error_bp"]), ("UNKNOWN", "", ""))
        self.assertEqual(affected["once_log_bp"], "1783.451889314899")
        independent = next(r for r in tables["monthly_pairs"] if (r["year"], r["month"], r["pair"]) == ("2020", 2, "H-M"))
        self.assertEqual(independent["status"], "OK")
        self.assertEqual(stats["status"], "PARTIAL")

    def test_blank_previous_date_keeps_point_in_time_valuation(self):
        def changed(root, table):
            result = read(root, table)
            if table == "months":
                result["2019", "B", 3]["prev_date"] = ""
            return result
        with patch("run.read", side_effect=changed):
            tables, _, _ = collect(ROOT)
        part = next(r for r in tables["bridge_months"] if (r["year"], r["month"], r["model"]) == ("2019", 3, "B"))
        self.assertEqual((part["month_status"], part["link_status"], part["mistaken_step_q"]), ("OK", "UNKNOWN", ""))
        self.assertTrue(part["cumulative_once_log_bp"])

    def test_conflicting_december_verification_stops_dependent_row(self):
        def changed(root, table):
            result = read(root, table)
            if table == "end":
                result["2020", "B", 10, 3]["fee_micro"] = "0"
            return result
        with patch("run.read", side_effect=changed):
            tables, stats, _ = collect(ROOT)
        target = next(r for r in tables["close"] if (r["year"], r["month"], r["model"], r["b"], r["f"]) ==
                      ("2020", 12, "B", 10, 3))
        self.assertEqual((target["status"], target["reason"], target["value_micro"]), ("STOP", "YEAR_END_CONFLICT/fee_micro", ""))
        self.assertTrue(target["slip_micro"])
        self.assertEqual(stats["year_end_controls"], {"PASS": 269, "STOP": 1})
        self.assertEqual(stats["status"], "PARTIAL")

    def test_missing_month_is_not_a_zero_amount(self):
        def changed(root, table):
            result = read(root, table)
            if table == "months":
                result.pop(("2020", "M", 12))
            return result
        with patch("run.read", side_effect=changed):
            tables, stats, _ = collect(ROOT)
        key = ("2020", "M")
        row = next(r for r in tables["bridge"] if (r["year"], r["model"]) == key)
        self.assertEqual((row["status"], row["once_log_bp"]), ("UNKNOWN", ""))
        self.assertEqual(stats["year_end_controls"], {"PASS": 240, "UNKNOWN": 30})
        self.assertEqual(stats["missing_execution_records"], "UNKNOWN")

    def test_contract_files_and_embedded_demo(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "result"
            run(ROOT, out)
            self.assertEqual(len(list(out.iterdir())), 7)
            with (out / "close.csv").open(newline="", encoding="utf-8") as file:
                reader = csv.DictReader(file)
                self.assertEqual((reader.fieldnames or [])[:9],
                                 ["year", "month", "model", "b", "f", "slip_micro", "fee_micro", "overstatement_micro", "value_micro"])
            web = (out / "demo.html").read_text(encoding="utf-8")
            self.assertNotRegex(web, r'(?:src|href)\s*=\s*["\']https?://')
            self.assertNotIn("fetch(", web)
            for key in ("year", "month", "b", "f"):
                self.assertIn(f'<select id="{key}">', web)
            content = re.search(r'<script id="data" type="application/json">(.*?)</script>', web)
            assert content is not None
            data = json.loads(content.group(1))
            self.assertEqual(len(data["rows"]), 108)
            self.assertEqual(data["rows"]["2020/B/12"]["nav"], "119590087005")


if __name__ == "__main__":
    unittest.main()
