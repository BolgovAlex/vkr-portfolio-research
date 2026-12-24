"""Проверки границ условной глубины и сохраненных подач"""

import copy
import csv
import sys
import unittest
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))
import depth


class MinimumTests(unittest.TestCase):
    def test_exact_threshold_and_symmetric_sides(self):
        buy = depth.minimum("BUY", 10, "100", "101")
        sell = depth.minimum("SELL", 10, "100", "99")
        for result in (buy, sell):
            self.assertEqual((result["required_first_shares"], result["worst_bps"], result["previous_worst_bps"]),
                             (9, Fraction(10), Fraction(20)))
            self.assertEqual(result["previous_first_shares"], 8)
            self.assertEqual(result["price_limit_relation"], "DISTINCT")
            self.assertIsNone(result["same_price_full_depth_requirement"])

    def test_one_share_and_equal_limit(self):
        one = depth.minimum("SELL", 1, "100", "95")
        self.assertEqual((one["required_first_shares"], one["worst_bps"], one["previous_worst_bps"]),
                         (1, 0, 500))
        for side in ("BUY", "SELL"):
            equal = depth.minimum(side, 10, "100", "100")
            self.assertEqual((equal["required_first_shares"], equal["worst_bps"], equal["previous_worst_bps"]),
                             (0, 0, None))
            self.assertEqual((equal["price_limit_relation"], equal["same_price_full_depth_requirement"]), ("EQUAL", 10))

    def test_zero_depth_can_meet_inclusive_ten_basis_points(self):
        result = depth.minimum("BUY", 1, "100", "100.10")
        self.assertEqual((result["required_first_shares"], result["worst_bps"], result["previous_first_shares"]),
                         (0, 10, None))

    def test_exact_minimum_matches_enumeration(self):
        for side in ("BUY", "SELL"):
            for quantity in (1, 2, 7, 37, 100):
                for gap in (Fraction(0), Fraction(1, 100), Fraction(1), Fraction(9, 2)):
                    first = Fraction(100)
                    limit = first + gap if side == "BUY" else first - gap
                    result = depth.minimum(side, quantity, first, limit)
                    expected = next(k for k in range(quantity + 1)
                                    if Fraction(10000 * (quantity - k)) * gap / (quantity * first) <= 10)
                    self.assertEqual(result["required_first_shares"], expected, (side, quantity, gap))

    def test_large_quantity_uses_exact_integers(self):
        quantity = 10 ** 30 + 1
        result = depth.minimum("BUY", quantity, "100", "101")
        self.assertLessEqual(result["worst_bps"], 10)
        self.assertGreater(result["previous_worst_bps"], 10)
        self.assertEqual(result["required_first_shares"], quantity - quantity // 10)

    def test_invalid_inputs_and_limits_stop(self):
        cases = (("HOLD", 1, "100", "101"), ("BUY", 0, "100", "101"),
                 ("BUY", True, "100", "101"), ("BUY", 1.0, "100", "101"),
                 ("BUY", 1, "0", "101"), ("BUY", 1, "100", "0"),
                 ("BUY", 1, "100", "99"), ("SELL", 1, "100", "101"),
                 ("BUY", 1, "NaN", "101"), ("BUY", 1, " 100", "101"))
        for case in cases:
            with self.subTest(case=case), self.assertRaises(depth.Stop):
                depth.minimum(*case)


class CoverageTests(unittest.TestCase):
    def test_partial_depth_reports_only_partial_price(self):
        result = depth.coverage("SELL", 10, "100", "95", 2, 4)
        self.assertEqual((result["full_coverage_status"], result["modeled_covered_shares"], result["modeled_uncovered_shares"]),
                         ("NOT_PROVEN", 4, 6))
        self.assertEqual((result["partial_worst_average_usd"], result["partial_worst_bps"]), (Fraction(195, 2), 250))
        self.assertIsNone(result["full_worst_average_usd"])
        self.assertEqual(result["full_threshold_status"], "UNKNOWN")
        self.assertEqual((result["observed_depth"], result["actual_execution"], result["actual_slippage"]),
                         ("UNKNOWN", "UNKNOWN", "UNKNOWN"))

    def test_zero_or_unknown_depth_does_not_invent_price(self):
        absent = depth.coverage("BUY", 10, "100", "101", 0, 0)
        self.assertEqual((absent["full_coverage_status"], absent["modeled_covered_shares"]), ("NOT_PROVEN", 0))
        self.assertIsNone(absent["partial_worst_average_usd"])
        unknown = depth.coverage("BUY", 10, "100", "101", None, None)
        self.assertEqual(unknown["full_coverage_status"], "UNKNOWN")
        for field in ("modeled_covered_shares", "modeled_uncovered_shares", "partial_worst_average_usd", "partial_worst_bps"):
            self.assertIsNone(unknown[field])
        partly_known = depth.coverage("BUY", 10, "100", "101", None, 4)
        self.assertEqual((partly_known["full_coverage_status"], partly_known["modeled_covered_shares"]), ("NOT_PROVEN", 4))
        self.assertIsNone(partly_known["partial_worst_average_usd"])

    def test_known_first_depth_covers_all_without_known_total_depth(self):
        covered = depth.coverage("BUY", 10, "100", "101", 10, None)
        self.assertEqual((covered["full_coverage_status"], covered["modeled_covered_shares"], covered["modeled_uncovered_shares"]),
                         ("CONDITIONAL_SUFFICIENT", 10, 0))
        self.assertEqual((covered["partial_worst_average_usd"], covered["full_worst_average_usd"], covered["partial_worst_bps"]),
                         (100, 100, 0))
        self.assertEqual((covered["first_depth_status"], covered["total_depth_status"], covered["observed_depth"]),
                         ("CONDITIONAL", "UNKNOWN", "UNKNOWN"))
        partial = depth.coverage("BUY", 10, "100", "101", 9, None)
        self.assertEqual(partial["full_coverage_status"], "UNKNOWN")
        self.assertIsNone(partial["modeled_covered_shares"])

    def test_sufficient_depth_and_cost_are_separate(self):
        good = depth.coverage("BUY", 10, "100", "101", 9, 10)
        bad = depth.coverage("BUY", 10, "100", "101", 8, 10)
        self.assertEqual((good["full_coverage_status"], good["full_threshold_status"], good["partial_worst_bps"]),
                         ("CONDITIONAL_SUFFICIENT", "WITHIN_10_BPS", 10))
        self.assertEqual((bad["full_coverage_status"], bad["full_threshold_status"], bad["partial_worst_bps"]),
                         ("CONDITIONAL_SUFFICIENT", "ABOVE_10_BPS", 20))
        self.assertEqual(good["full_worst_average_usd"], Fraction(1001, 10))

    def test_invalid_depth_is_rejected(self):
        for first, total in ((11, 12), (5, 4), (-1, 10), (1, -1), (True, 4), (1.0, 4), ("", 4)):
            with self.subTest(first=first, total=total), self.assertRaises(depth.Stop):
                depth.coverage("BUY", 10, "100", "101", first, total)

    def test_equal_limit_with_unknown_first_depth(self):
        for side in ("BUY", "SELL"):
            with self.subTest(side=side, total=10):
                full = depth.coverage(side, 10, "100", "100", None, 10)
                self.assertEqual(full["full_coverage_status"], "CONDITIONAL_SUFFICIENT")
                self.assertEqual((full["partial_worst_average_usd"], full["partial_worst_bps"],
                                  full["full_worst_average_usd"], full["full_threshold_status"]),
                                 (100, 0, 100, "WITHIN_10_BPS"))
                self.assertEqual((full["first_depth_status"], full["observed_depth"],
                                  full["actual_execution"], full["actual_slippage"]),
                                 ("UNKNOWN", "UNKNOWN", "UNKNOWN", "UNKNOWN"))
            with self.subTest(side=side, total=4):
                part = depth.coverage(side, 10, "100", "100", None, 4)
                self.assertEqual((part["full_coverage_status"], part["modeled_covered_shares"],
                                  part["modeled_uncovered_shares"]), ("NOT_PROVEN", 4, 6))
                self.assertEqual((part["partial_worst_average_usd"], part["partial_worst_bps"]), (100, 0))
                self.assertIsNone(part["full_worst_average_usd"])
                self.assertEqual((part["full_threshold_status"], part["first_depth_status"]), ("UNKNOWN", "UNKNOWN"))
            with self.subTest(side=side, total=0):
                absent = depth.coverage(side, 10, "100", "100", None, 0)
                self.assertEqual(absent["full_coverage_status"], "NOT_PROVEN")
                self.assertIsNone(absent["partial_worst_average_usd"])
                self.assertIsNone(absent["full_worst_average_usd"])


class SavedInputsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = {path: (ROOT / path).read_bytes() for path in depth.PINS}
        cls.orders = depth._index(depth._csv(cls.raw[depth.ORDERS], depth.ORDER_FIELDS, "orders"), depth.TRADE, "orders")
        cls.fills = depth._index(depth._csv(cls.raw[depth.FILLS], depth.FILL_FIELDS, "fills"), depth.TRADE, "fills")

    def test_all_saved_orders_match_independent_enumeration(self):
        result = depth.build(self.raw.__getitem__)
        self.assertEqual(len(result), 64)
        self.assertEqual(sum(row["side"] == "BUY" for row in result), 50)
        self.assertEqual(sum(row["side"] == "SELL" for row in result), 14)
        for row in result:
            q, first, limit = row["quantity"], row["first_price_usd"], row["limit_price_usd"]
            gap = limit - first if row["side"] == "BUY" else first - limit
            expected = next(k for k in range(q + 1) if Fraction(10000 * (q - k)) * gap / (q * first) <= 10)
            self.assertEqual(row["required_first_shares"], expected)
            self.assertEqual((row["observed_first_depth"], row["observed_total_depth"], row["actual_execution"], row["actual_slippage"]),
                             ("UNKNOWN", "UNKNOWN", "UNKNOWN", "UNKNOWN"))
            self.assertEqual((row["scope"], row["authorization"]), ("TEST_ONLY", "NOT_GRANTED"))

    def test_source_hash_missing_and_duplicate_stop(self):
        def altered(path):
            return self.raw[path] + b"x" if path == depth.ORDERS else self.raw[path]
        with self.assertRaises(depth.Stop) as caught:
            depth.build(altered)
        self.assertEqual((caught.exception.key, caught.exception.action), ({"path": depth.ORDERS}, "verify_source"))
        def missing(path):
            raise FileNotFoundError(path)
        with self.assertRaises(depth.Stop) as caught:
            depth.build(missing)
        self.assertEqual(caught.exception.key, {"path": depth.ORDERS})
        first = next(iter(self.orders.values()))
        with self.assertRaises(depth.Stop):
            depth._index([first, first], depth.TRADE, "orders")

    def test_bad_fill_key_quantity_or_price_is_rejected_with_key(self):
        key = next(iter(self.orders))
        order, fill = copy.deepcopy(self.orders[key]), copy.deepcopy(self.fills[key])
        changed = dict(fill, archived_fill="0")
        with self.assertRaises(depth.Stop) as caught:
            depth._record(order, changed)
        self.assertEqual(caught.exception.key, dict(zip(depth.TRADE, key)))
        with self.assertRaises(depth.Stop):
            depth._record(order, dict(fill, security_id="CUSIP.OTHER"))
        with self.assertRaises(depth.Stop):
            depth._record(order, dict(fill, fill_price_usd="0"))
        with self.assertRaises(depth.Stop):
            depth._record(dict(order, execution="2021-01-04"), dict(fill, execution="2021-01-04"))

    def test_commission_does_not_enter_depth_bound(self):
        key = next(iter(self.orders))
        order, fill = self.orders[key], self.fills[key]
        self.assertEqual(depth._record(order, fill), depth._record(order, dict(fill, commission_usd="999999")))
        self.assertEqual(depth._record(order, fill), depth._record(dict(order, signal_mark_usd="1"), fill))

    def test_cases_preserve_boundary_and_unknown(self):
        cases = {row["case"]: row for row in depth.examples()}
        self.assertEqual(cases["equality_threshold"]["worst_bps"], 10)
        self.assertEqual((cases["unknown_depth"]["first_depth"], cases["unknown_depth"]["full_coverage_status"]),
                         ("UNKNOWN", "UNKNOWN"))
        self.assertEqual((cases["no_depth"]["partial_worst_average_usd"], cases["insufficient_depth"]["full_worst_average_usd"]),
                         ("UNKNOWN", "UNKNOWN"))
        self.assertEqual((cases["price_at_limit"]["required_first_shares"], cases["price_at_limit"]["same_price_full_depth_requirement"]),
                         (0, 10))
        self.assertEqual((cases["known_first_full_total_unknown"]["total_depth"], cases["known_first_full_total_unknown"]["full_coverage_status"]),
                         ("UNKNOWN", "CONDITIONAL_SUFFICIENT"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
