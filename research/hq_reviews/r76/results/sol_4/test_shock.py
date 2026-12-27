import json
import unittest
from fractions import Fraction

from shock import shock_analysis


class ShockTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.analysis = shock_analysis()
        tables = cls.analysis["rows"]
        cls.thresholds = {row["security_id"]: row for row in tables["shock_thresholds.csv"]}
        cls.grid = {row["shock_bp"]: row for row in tables["shock_grid.csv"]}
        cls.detail = {(row["shock_bp"], row["security_id"]): row for row in tables["shock_detail.csv"]}

    def test_exact_thresholds_and_integer_tick_room(self):
        expected = (
            ("SYNTHETIC_01", 0, "25", True, True),
            ("SYNTHETIC_02", 0, "5000/203", False, True),
            ("SYNTHETIC_03", 50, "101/4", True, True),
            ("SYNTHETIC_04", -1, "-10", False, False),
        )
        fields = ("slack_cents", "threshold_bp", "inclusive", "baseline_passes")
        for issue, *values in expected:
            with self.subTest(issue=issue):
                self.assertEqual([self.thresholds[issue][key] for key in fields], values)

    def test_half_cent_on_buys_and_sales(self):
        expected = (
            ("24", "SYNTHETIC_02", 193, -15),
            ("5000/203", "SYNTHETIC_02", 192, 0),
            ("25", "SYNTHETIC_01", 210, 10),
            ("251/10", "SYNTHETIC_01", 211, 0),
            ("101/4", "SYNTHETIC_03", 21_000, 5),
            ("253/10", "SYNTHETIC_03", 21_001, 0),
        )
        for shock_bp, issue, price, filled in expected:
            with self.subTest(shock_bp=shock_bp, issue=issue):
                row = self.detail[shock_bp, issue]
                self.assertEqual((row["shifted_close_cents"], row["filled"]), (price, filled))

    def test_threshold_inequality_matches_every_rounded_price(self):
        self.assertEqual(len(self.detail), 32)
        for (shock_bp, issue), row in self.detail.items():
            shock = Fraction(shock_bp)
            threshold = self.thresholds[issue]
            end = Fraction(threshold["threshold_bp"])
            before_end = shock < end or (shock == end and threshold["inclusive"])
            self.assertEqual(bool(row["filled"]), before_end)
            if not before_end:
                for key in ("gross_micro", "base_micro", "drift_micro", "fee_micro", "cost_micro"):
                    self.assertEqual(row[key], 0)
                self.assertGreater(row["rejected_signal_micro"], 0)

    def test_accounting_reconciles_base_cost_and_rejected_amount(self):
        for shock_bp, row in self.grid.items():
            with self.subTest(shock_bp=shock_bp):
                self.assertEqual(row["submitted"], row["fills"] + row["rejected"])
                self.assertEqual(row["base_micro"] + row["rejected_signal_micro"], 1_070_450_000)
                self.assertEqual(row["cost_micro"], row["drift_micro"] + row["fee_micro"])
                self.assertEqual(row["fee_micro"], 3 * row["gross_micro"] // 10_000)
                self.assertEqual(Fraction(row["rejected_signal_share"]),
                                 Fraction(row["rejected_signal_micro"], 1_070_450_000))
        start = self.grid["0"]
        self.assertEqual((start["filled_shares"], start["gross_micro"], start["cost_micro"],
                          start["rejected_signal_share"]), (30, 1_097_450_000, 50_329_235, "400/21409"))
        penultimate = self.grid["101/4"]
        self.assertEqual((penultimate["filled_shares"], penultimate["cost_micro"],
                          penultimate["rejected_signal_share"]), (5, 50_315_000, "1409/21409"))
        empty = self.grid["253/10"]
        self.assertEqual((empty["filled_shares"], empty["gross_micro"], empty["cost_micro"],
                          empty["rejected_signal_share"]), (0, 0, 0, "1"))

    def test_json_round_trip(self):
        self.assertEqual(json.loads(json.dumps(self.analysis, allow_nan=False)), self.analysis)


if __name__ == "__main__":
    unittest.main()
