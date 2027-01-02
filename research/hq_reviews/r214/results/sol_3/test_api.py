from decimal import Decimal
from fractions import Fraction
import unittest

from api import _mix, coverage, feed, study


def packet(missing="0.25", known=9, positive_unknown=1):
    return {
        "active": 2,
        "nodes": {str(q): {"H_bp": "12", "B_bp": "9", "MID_bp": "10"} for q in feed.QUANTILES},
        "coverage": {"rows": 10, "known_rows": known, "positive_known": known,
                     "positive_unknown": positive_unknown, "mean_missing_share": missing},
    }


class CoverageTests(unittest.TestCase):
    def test_equal_months_and_pooled_rows_give_different_thresholds(self):
        # В одном месяце отсутствует одна из двух строк, в другом известны все восемь
        result = coverage(packet())
        self.assertEqual(result["coverage"]["mean_missing_share"], "0.25")
        self.assertEqual(result["coverage"]["pooled_positive_unknown_share"], "0.1")
        h, b = (result["comparisons"][model] for model in ("H", "B"))
        self.assertEqual((h["gap_bp"], b["gap_bp"]), ("2", "-1"))
        self.assertEqual((h["critical_k_bp"], b["critical_k_bp"]), ("8", "4"))
        self.assertEqual((h["observed_sign"], b["observed_sign"]), ("POSITIVE", "NEGATIVE"))
        self.assertEqual((h["interval_at_k_1_bp"]["low"], h["interval_at_k_1_bp"]["high"]), ("1.75", "2.25"))
        self.assertEqual((b["interval_at_k_1_bp"]["low"], b["interval_at_k_1_bp"]["high"]), ("-1.25", "-0.75"))
        self.assertEqual(h["without_k_bound"]["status"], "UNKNOWN")

    def test_no_missing_mass_and_observed_tie(self):
        c = packet(missing="0", known=10, positive_unknown=0)
        for node in c["nodes"].values():
            node["B_bp"] = "10"
        result = coverage(c)["comparisons"]
        self.assertEqual(result["H"]["critical_k_status"], "NO_MISSING_MASS")
        self.assertIsNone(result["H"]["critical_k_bp"])
        self.assertEqual(result["H"]["without_k_bound"]["interval_bp"]["low"], "2")
        self.assertEqual(result["B"]["critical_k_status"], "ZERO_GAP")
        self.assertEqual(result["B"]["critical_k_bp"], "0")

    def test_critical_late_weight_excludes_equality(self):
        result, region = _mix(Fraction(2), Fraction(-1), Fraction(0), Fraction(2, 3))
        self.assertEqual(result["threshold_status"], "CROSS")
        self.assertEqual(result["at_actual_share_bp"], "0")
        self.assertEqual(region, (Fraction(0), Fraction(2, 3), True, False))
        tie, point = _mix(Fraction(1), Fraction(0), Fraction(0), Fraction(1))
        self.assertEqual(tie["threshold_status"], "TOUCH")
        self.assertEqual(point, (Fraction(0), Fraction(1), True, False))

    def test_unknown_level_preserves_other_comparison(self):
        c = packet()
        c["nodes"]["1"]["H_bp"] = None
        result = coverage(c)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertIsNone(result["comparisons"]["H"]["gap_bp"])
        self.assertEqual(result["comparisons"]["B"]["gap_bp"], "-1")

    def test_contradictory_weighted_mean_stops(self):
        with self.assertRaisesRegex(ValueError, "^STOP"):
            _mix(Fraction(2), Fraction(-1), Fraction(2), Fraction(1, 3))

    def test_archive_critical_weights_and_panel(self):
        report = study()
        self.assertEqual(set(report), {"cases", "summary", "panel"})
        self.assertEqual(len(report["cases"]), 9)
        summary = report["summary"]
        self.assertEqual(summary["active_months"], {"STRICT": 205, "LATE": 30, "ALL": 235})
        self.assertTrue(summary["mid_beats_both_at_actual_share"])
        common = summary["common_strict_win"]
        cutoff = Decimal(common["high"]).quantize(Decimal("0.000000000001"))
        self.assertEqual(cutoff, Decimal("0.709659384228"))
        self.assertFalse(common["high_closed"])
        for weight in feed.WEIGHTS:
            self.assertEqual(report["cases"][f"LATE/{weight}"]["comparisons"]["B"]["observed_sign"], "NEGATIVE")
            self.assertEqual(report["cases"][f"ALL/{weight}"]["comparisons"]["B"]["observed_sign"], "POSITIVE")
        self.assertEqual(summary["all_min_critical_k"]["weight"], "B")
        self.assertEqual(summary["all_min_critical_k"]["comparator"], "B")
        critical_k = Decimal(summary["all_min_critical_k"]["bp"]).quantize(Decimal("0.00000001"))
        self.assertEqual(critical_k, Decimal("623.14345089"))

        panel = report["panel"]
        self.assertEqual(set(panel), {"title", "answer", "note", "columns", "rows"})
        self.assertEqual(len(panel["rows"]), 6)
        self.assertTrue(2 <= len(panel["columns"]) <= 6)
        self.assertTrue(all(type(cell) is str for row in [panel["columns"], *panel["rows"]] for cell in row))
        self.assertTrue(all(len(row) == len(panel["columns"]) for row in panel["rows"]))
