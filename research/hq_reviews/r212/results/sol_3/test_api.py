from fractions import Fraction
import unittest

from api import _gate, constraints, study


def homogeneous_example():
    return {
        "months": 12,
        "left": {
            "archive": {
                "FREE": {"drawdown": "0.15"},
                "5": {"drawdown": "0.24"},
                "7": {"drawdown": "0.25"},
                "10": {"drawdown": "0.26"},
            },
            "bands": {"10": {"turn_lo": "4.50", "turn_hi": "4.50"}},
        },
        "right": {
            "archive": {
                "FREE": {"drawdown": "0.12"},
                "5": {"drawdown": "0.20"},
                "7": {"drawdown": "0.21"},
                "10": {"drawdown": "0.22"},
            },
            "bands": {"10": {"turn_lo": "4.25", "turn_hi": "4.25"}},
        },
    }


class ConstraintTests(unittest.TestCase):
    def test_incomparable_costs_do_not_make_a_drawdown_anchor(self):
        result = constraints(homogeneous_example())
        level = result["levels"]["10"]
        self.assertEqual(level["drawdown_sources"]["left"]["archive"], {"low": "5", "high": "10"})
        self.assertEqual(level["drawdown_sources"]["right"]["archive"], {"low": "5", "high": "10"})
        self.assertEqual(level["drawdown_pp"], {"low": "2.000000000000", "high": "6.000000000000"})
        self.assertEqual(level["dd_status"], "UNKNOWN")
        self.assertEqual(level["turnover_pp"], {"low": "25.000000000000", "high": "25.000000000000"})
        self.assertEqual(level["turn_status"], "PASS")

    def test_limits_are_one_sided_and_include_equality(self):
        self.assertEqual(_gate((Fraction(-100), Fraction(5)), 5), "PASS")
        self.assertEqual(_gate((Fraction(5), Fraction(5)), 5), "PASS")
        self.assertEqual(_gate((Fraction(5), Fraction(6)), 5), "UNKNOWN")
        self.assertEqual(_gate((Fraction("5.000000000000000001"), Fraction(6)), 5), "FAIL")
        self.assertEqual(_gate((Fraction(25), Fraction(26)), 25), "UNKNOWN")

    def test_uncovered_high_cost_keeps_only_the_provable_side(self):
        level = constraints(homogeneous_example())["levels"]["50"]
        sources = level["drawdown_sources"]
        self.assertEqual(sources["left"]["archive"], {"low": "10", "high": None})
        self.assertEqual(sources["right"]["archive"], {"low": "10", "high": None})
        self.assertEqual(level["drawdown_pp"], {"low": "-74.000000000000", "high": "78.000000000000"})
        self.assertEqual(level["var_status"], "UNKNOWN")

    def test_invalid_archive_bracket_stops(self):
        example = homogeneous_example()
        example["left"]["archive"]["5"]["drawdown"] = "0.27"
        with self.assertRaisesRegex(ValueError, "^STOP"):
            constraints(example)

    def test_archived_primary_bounds_and_report_contract(self):
        report = study()
        self.assertEqual(set(report), {"cases", "summary", "panel"})
        self.assertEqual(len(report["cases"]), 6)
        level = report["cases"]["STRICT/H-M"]["levels"]["10"]
        self.assertEqual((level["turn_status"], level["dd_status"]), ("PASS", "PASS"))
        self.assertEqual(level["turnover_pp"], {"low": "13.637684521650", "high": "15.487764229871"})
        self.assertEqual(report["cases"]["STRICT/H-M"]["levels"]["25"]["dd_status"], "UNKNOWN")
        self.assertEqual(report["cases"]["STRICT/H-M"]["levels"]["50"]["dd_status"], "UNKNOWN")
        low = 100 * (Fraction("0.2947098996601679") - Fraction("0.29042016844209917"))
        high = 100 * (Fraction("0.3003788457997144") - Fraction("0.28609584684572964"))
        rounded_low, rounded_high = (Fraction(level["drawdown_pp"][key]) for key in ("low", "high"))
        self.assertLessEqual(rounded_low, low)
        self.assertGreaterEqual(rounded_high, high)
        self.assertLess(low - rounded_low, Fraction(1, 10**12))
        self.assertLess(rounded_high - high, Fraction(1, 10**12))
        self.assertEqual(report["summary"]["at_10"]["STRICT/B-H"], {"turn_status": "FAIL", "dd_status": "FAIL"})
        self.assertEqual(report["summary"]["at_10"]["FLAT/H-E"], {"turn_status": "FAIL", "dd_status": "PASS"})

        panel = report["panel"]
        self.assertEqual(set(panel), {"title", "answer", "note", "columns", "rows"})
        self.assertEqual(panel["rows"][0][0:2], ["STRICT H-M", "10"])
        self.assertTrue(2 <= len(panel["columns"]) <= 6)
        self.assertTrue(2 <= len(panel["rows"]) <= 12)
        self.assertTrue(all(type(cell) is str for row in [panel["columns"], *panel["rows"]] for cell in row))
        self.assertTrue(all(len(row) == len(panel["columns"]) for row in panel["rows"]))
