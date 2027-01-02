from decimal import Decimal
import unittest

from api import expenses, study


def comparison():
    return {
        "left": {"nav_usd": "110000", "buy_usd": "5000", "sell_usd": "3000",
                 "exit_usd": "1000", "turnover": "8", "fees_usd": "2.4"},
        "right": {"nav_usd": "115000", "buy_usd": "4000", "sell_usd": "6000",
                  "exit_usd": "1300", "turnover": "5", "fees_usd": "3"},
        "log_bp": {"fee": "-9.05"},
        "years": [{
            "year": 2000, "end": "2000-12-29", "left": {"fees": "2.4"}, "right": {"fees": "3"},
            "log_bp": {"fee": "-9.05"},
        }],
    }


class ExpenseTests(unittest.TestCase):
    def test_exact_split_includes_each_exit_once(self):
        result = expenses(comparison())
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["left"]["volume_usd"], "8000.000000")
        self.assertEqual(result["right"]["volume_usd"], "10000.000000")
        self.assertEqual(result["left"]["scale_usd"], "1000.000000")
        self.assertEqual(result["right"]["scale_usd"], "2000.000000")
        self.assertEqual(result["paid_delta_usd"], "-0.600000")
        self.assertEqual(result["turnover_effect_usd"], "1.350000")
        self.assertEqual(result["scale_effect_usd"], "-1.950000")
        self.assertEqual(result["fee_log_bp"], "-9.050000")
        self.assertEqual(result["linear_log_bp"], "-9.000000")
        self.assertTrue(result["opposite_cost_order"])

    def test_zero_turnover_leaves_scale_and_split_unknown(self):
        case = comparison()
        case["left"].update(buy_usd="0", sell_usd="0", turnover="0", fees_usd="0", exit_usd="0")
        case["log_bp"]["fee"] = "15.02"
        case["years"][0]["left"]["fees"] = "0"
        case["years"][0]["log_bp"]["fee"] = "15.02"
        result = expenses(case)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["left"]["turnover"], "0.000000")
        self.assertIsNone(result["left"]["scale_usd"])
        self.assertIsNone(result["turnover_effect_usd"])
        self.assertIsNone(result["scale_effect_usd"])
        self.assertEqual(result["paid_delta_usd"], "-3.000000")
        self.assertEqual(result["linear_log_bp"], "15.000000")

    def test_missing_value_stays_distinct_from_zero(self):
        case = comparison()
        case["left"]["buy_usd"] = None
        result = expenses(case)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertIsNone(result["left"]["volume_usd"])
        self.assertEqual(result["paid_delta_usd"], "-0.600000")
        self.assertEqual(result["linear_log_bp"], "-9.000000")

    def test_invalid_tariff_stops_dependent_case(self):
        case = comparison()
        case["left"]["fees_usd"] = "2.410001"
        with self.assertRaisesRegex(ValueError, "^STOP"):
            expenses(case)

    def test_archive_amounts_and_report_panel(self):
        result = study()
        self.assertEqual(set(result), {"cases", "summary", "panel"})
        self.assertEqual(len(result["cases"]), 6)
        strict = result["cases"]["STRICT/B-H"]
        self.assertEqual(strict["paid_delta_usd"], "-1771.969232642179")
        self.assertEqual(strict["fee_log_bp"], "-19.142249028922546")
        self.assertEqual(Decimal(strict["linear_log_bp"]), Decimal("-19.13718491865774"))
        self.assertEqual(Decimal(strict["linear_gap_bp"]), Decimal("-0.005064110264806"))
        self.assertEqual(Decimal(strict["paid_residual_usd"]), Decimal("0.0000000000005"))
        self.assertEqual([row["year"] for row in strict["top_years"]], [2014, 2017, 2016])
        self.assertEqual(strict["dominant_effect"], "SCALE")
        effect = Decimal(strict["turnover_effect_usd"]) + Decimal(strict["scale_effect_usd"])
        self.assertLessEqual(abs(Decimal(strict["paid_delta_usd"]) - effect), Decimal("0.01"))
        self.assertEqual(result["summary"]["opposite_cost_order"], ["STRICT/B-H", "FLAT/B-H"])

        panel = result["panel"]
        self.assertEqual(set(panel), {"title", "answer", "note", "columns", "rows"})
        self.assertEqual(len(panel["rows"]), 6)
        self.assertEqual(panel["rows"][0][1], "-1 771,97")
        self.assertTrue(2 <= len(panel["columns"]) <= 6)
        self.assertTrue(all(type(cell) is str for row in [panel["columns"], *panel["rows"]] for cell in row))
        self.assertTrue(all(len(row) == len(panel["columns"]) for row in panel["rows"]))
