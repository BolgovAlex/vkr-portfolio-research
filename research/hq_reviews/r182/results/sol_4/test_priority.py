"""Авторские проверки приоритета и границ публикации R182"""

from dataclasses import replace
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r182 import feed
from r182.results.sol_4.api import _resolution, priority, study


class TestPriority(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = study()

    def test_priority_reverses_for_nine_scopes(self):
        self.assertEqual(self.result["reversals"], [
            dict(book=b, scope=s) for b in "HBM" for s in feed.SCOPES
        ])
        for name in feed.SCOPES:
            e = self.result["books"]["E"][name]
            self.assertEqual(e["zero"], 0)
            self.assertEqual(e["budget_pct_bounds"]["Z"], dict(low="0.000000", high="0.000000"))
            self.assertTrue(e["price_dominates_zero"])
            self.assertEqual(e["mean_p_over_mean_z"], dict(low=None, high=None, status="NO_ZERO_TARGETS"))

    def test_printed_zero_with_positive_count_only_has_lower_bound(self):
        for book, count, lower in (("B", 90, "28434062.36"), ("M", 97, "16611796.72")):
            with self.subTest(book=book):
                result = self.result["books"][book]["FLAT"]
                self.assertEqual((result["zero"], result["zero_budget_pct"]), (count, "0.000000"))
                self.assertEqual(result["budget_pct_bounds"]["Z"]["high"], "0.000001")
                self.assertEqual(result["mean_p_over_mean_z"],
                                 dict(low=lower, high=None, status="LOWER_BOUND_ONLY"))
                exact_low = (
                    Fraction(result["budget_pct_bounds"]["P"]["low"]) * count
                    / (Fraction(feed.PP) * result["missing"])
                )
                self.assertLessEqual(Fraction(lower), exact_low)
                self.assertLess(exact_low - Fraction(lower), Fraction(1, 100))

    def test_budget_order_uncertain_at_overlapping_intervals(self):
        book = feed.book("H")
        scope = book.scopes["STRICT"]
        changed = dict(scope.pct, missing_of_all_target_budget=Decimal("0.000002"),
                       zero_of_all_target_budget=Decimal("0.000001"))
        trial = replace(book, scopes=dict(book.scopes, STRICT=replace(scope, pct=changed)))
        result = priority(trial, "STRICT")
        self.assertIsNone(result["price_dominates_zero"])
        self.assertIsNone(result["rank_reverses"])

    def test_censoring_bounds_and_resolution_against_upper_u(self):
        expected = {"H": (12, 8), "B": (12, 7), "M": (10, 9), "E": (21, 15)}
        for book, counts in expected.items():
            detail = self.result["books"][book]["ALL"]["all_details"]
            self.assertEqual(detail["price_dominates_part"], dict(U=True, Z=True, R=True))
            p, u = (detail["parts_pct"][k] for k in ("P", "U"))
            for key, count in zip(("transfer_unknown", "right_edge"), counts, strict=True):
                row = detail["transfer"][key]
                self.assertEqual(row["count"], count)
                self.assertEqual(row["budget_pct"], dict(low="0.000000", high=u["high"]))
            threshold = detail["p_needed_to_beat_u_upper_pct"]
            self.assertTrue(threshold["strict"])
            self.assertEqual(threshold["status"], "POSSIBLE")
            self.assertLessEqual(Fraction(threshold["low"]), 100 * Fraction(u["high"]) / Fraction(p["high"]))
            self.assertGreaterEqual(Fraction(threshold["high"]), 100 * Fraction(u["high"]) / Fraction(p["low"]))
        self.assertEqual(self.result["books"]["H"]["ALL"]["all_details"]
                         ["p_needed_to_beat_u_upper_pct"]["high"], "19.390773")

    def test_strict_boundary_and_absent_budget(self):
        one, zero = Fraction(1), Fraction(0)
        exact = _resolution((one, one), one)
        self.assertEqual((exact["status"], exact["low"], exact["high"]),
                         ("IMPOSSIBLE", "100.000000", "100.000000"))
        self.assertEqual(_resolution((zero, zero), zero)["reason"], "NO_PRICE_BUDGET")
        ambiguous = _resolution((zero, one), Fraction(1, 2))
        self.assertEqual((ambiguous["status"], ambiguous["high"]), ("UNCERTAIN", None))


if __name__ == "__main__":
    unittest.main()
