"""Авторские проверки взноса, зачисления и первого микродоллара потери"""

from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r195 import feed
from r195.results.sol_3.api import funding, study


def _state(cash, old, marks, claims, active=None):
    return {
        "step": 72, "cash": cash, "old": old, "marks": marks, "claims": claims,
        "active": list(marks) if active is None else active,
        "nav": cash + sum(claims.values()) + sum(q * marks[k] * feed.CENT for k, q in old.items()),
    }


class FundingTests(unittest.TestCase):
    def test_published_cases_and_smallest_stress_threshold(self):
        result = study()
        self.assertEqual(len(result["cases"]), 54)
        main = result["summary"]["by_bp"]["10"]
        self.assertEqual((main["scenarios"], main["lower_deposit_with_full"]), (18, 16))
        self.assertEqual((main["full"]["cap_breaches"], main["none"]["cap_breaches"]), (0, 16))
        self.assertEqual(main["none"]["max_deposit"], 110_030_000)
        self.assertEqual(main["none"]["exit_failures"], 9)
        self.assertEqual(main["full"]["loss"]["S"]["reachable"], 9)
        self.assertEqual(main["full"]["loss"]["S"]["min_positive_first_loss"], 4_848_977)
        self.assertEqual(main["full"]["loss"]["ALL"]["max_deposit_at_full_loss"], 104_050_000)

        full = result["cases"]["B/full/caps/10"]["full"]
        none = result["cases"]["B/full/caps/10"]["none"]
        self.assertEqual((full["deposit"], none["deposit"]), (0, 6_810_000))
        self.assertEqual((full["credited_cash"], none["credited_cash"]), (258_283_544, 258_283_544))
        self.assertEqual(full["sale_claim"], 3_049_085)
        self.assertEqual(full["loss"]["ALL"]["total"], 120_119_036)
        self.assertEqual(full["loss"]["ALL"]["deposit_at_full_loss"], 99_430_000)
        first = full["loss"]["ALL"]["first_loss"]
        self.assertEqual(first, 20_692_630)
        self.assertEqual(full["nav"] - (first - 1), full["required_nav"])
        self.assertLess(full["nav"] - first, full["required_nav"])

    def test_fee_after_sale_of_another_issue_and_exit_are_separate(self):
        s = _state(7_900_000, {"TEST_A": 1, "TEST_B": 1}, {"TEST_A": 100, "TEST_B": 100},
                   {"71/D/TEST_A": 100_000}, ["TEST_A"])
        original = deepcopy(s)
        none = funding(s, "exit", 0, {})
        self.assertEqual((none["deposit"], none["status"], none["exit_ok"]), (0, "PASS", False))
        self.assertEqual(none["margin10_x10"], 0)
        self.assertEqual(none["loss"]["D"]["first_loss"], 1)

        full = funding(s, "exit", 0, {"TEST_B": 1})
        self.assertTrue(full["exit_ok"])
        self.assertEqual((full["fee"], full["nav"], full["deposit"]), (300, 9_999_700, feed.CENT))
        self.assertEqual(full["status"], "BREACH")
        self.assertEqual((full["cash"], full["sale_claim"], full["credited_cash"]), (7_900_000, 999_700, 8_000_000))
        self.assertEqual(full["loss"]["D"]["first_loss_status"], "INITIAL_BREACH")
        self.assertEqual(full["loss"]["S"]["first_loss"], 0)
        self.assertEqual(s, original)

    def test_total_limit_equality_and_strictly_positive_capital(self):
        marks = {f"TEST_{i}": 100 for i in range(10)}
        s = _state(2_499_985, dict.fromkeys(marks, 1), marks, {"71/D/TEST_0": 15})
        total = funding(s, "caps", 10, {})
        self.assertEqual(total["margin80_x10"], 0)
        self.assertGreater(total["margin10_x10"], 0)
        self.assertEqual(total["loss"]["D"]["first_loss"], 1)
        self.assertEqual(total["loss"]["D"]["deposit_at_full_loss"], feed.CENT)
        self.assertIsNone(total["loss"]["S"]["first_loss"])

        claim_only = _state(0, {}, {"TEST_A": 100}, {"71/D/TEST_A": 1}, [])
        empty = funding(claim_only, "caps", 9999, {})
        self.assertEqual(empty["required_nav"], 1)
        self.assertEqual(empty["loss"]["ALL"]["first_loss"], 1)
        self.assertEqual(empty["loss"]["ALL"]["deposit_at_full_loss"], feed.CENT)

    def test_unknown_fill_is_not_a_refusal_and_bool_stops(self):
        s = _state(8_999_999, {"TEST_A": 1}, {"TEST_A": 100}, {"71/S/TEST_A": 1})
        unknown = funding(s, "caps", 10, None)
        self.assertEqual(unknown["status"], "UNKNOWN")
        self.assertIsNone(unknown["deposit"])
        self.assertIsNone(unknown["loss"]["S"]["first_loss"])
        self.assertEqual(unknown["credited_cash"], 9_000_000)
        self.assertEqual(unknown["loss"]["S"]["total"], 1)
        with self.assertRaisesRegex(ValueError, "^STOP"):
            funding(s, "caps", True, {})
        with self.assertRaisesRegex(ValueError, "^STOP"):
            funding(s, "caps", 10, {"TEST_A": True})


if __name__ == "__main__":
    unittest.main()
