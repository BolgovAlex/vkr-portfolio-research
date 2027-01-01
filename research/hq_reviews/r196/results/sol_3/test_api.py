"""Авторские проверки минимального цента и знаменателя при переоценке"""

from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r196 import feed
from r196.results.sol_3.api import funding, study


def _state(cash, marks, active=None):
    return {
        "step": 72, "cash": cash, "claims": {}, "old": dict.fromkeys(marks, 1),
        "active": list(marks) if active is None else active, "marks": marks,
        "nav": cash + feed.CENT * sum(marks.values()),
    }


class FundingTests(unittest.TestCase):
    def test_published_primary_radius_and_price_of_independence(self):
        result = study()
        self.assertEqual(len(result["cases"]), 72)
        main = result["summary"]["by_radius"]["100"]
        self.assertEqual((main["scenarios"], main["base_lower"], main["base_equal"]), (18, 16, 2))
        self.assertEqual(main["base"]["positive_spot"], 0)
        self.assertEqual(main["base"]["positive_deposit"], 6)
        self.assertEqual(main["base"]["max_deposit"]["amount"], 5_030_000)
        self.assertEqual(main["required"]["max_denominator_addition"],
                         {"key": "B/full/caps/100", "amount": 6_410_000})

        row = result["cases"]["B/full/caps/100"]["required"]
        self.assertEqual((row["spot_deposit"], row["single_deposit"], row["deposit"]),
                         (6_810_000, 15_870_000, 22_280_000))
        self.assertEqual((row["protection_deposit"], row["denominator_addition"]), (15_470_000, 6_410_000))
        self.assertEqual(row["binding"], ["TEST_C"])
        self.assertEqual(row["continuous_threshold"]["independent"], {"numerator": 22_272_556, "denominator": 1})
        self.assertEqual(row["previous_cent"], {"deposit": 22_270_000, "violations": {"TEST_C": -25_560_000}})

    def test_issuer_ties_and_last_cent(self):
        s = _state(8 * feed.USD, {"TEST_A": 100, "TEST_B": 100})
        original = deepcopy(s)
        row = funding(s, "caps", 100, {})
        self.assertEqual((row["spot_deposit"], row["single_deposit"], row["deposit"]), (0, 90_000, 100_000))
        self.assertEqual(row["binding"], ["TEST_A", "TEST_B"])
        self.assertEqual(row["at_deposit"]["margins"]["TEST_A"], 0)
        self.assertEqual(row["at_deposit"]["margins"]["TEST_B"], 0)
        self.assertEqual(set(row["previous_cent"]["violations"]), {"TEST_A", "TEST_B"})
        self.assertEqual(s, original)

    def test_fractional_micro_total_threshold_binds_before_rounding(self):
        marks = {f"TEST_{i}": 100 for i in range(9)}
        marks["TEST_0"] = 101
        s = _state(2_252_500, marks)
        row = funding(s, "caps", 1, {})
        self.assertEqual(row["continuous_threshold"]["independent"], {"numerator": 901, "denominator": 4})
        self.assertEqual(row["binding"], ["TOTAL"])
        self.assertEqual((row["spot_deposit"], row["single_deposit"], row["deposit"]), (0, feed.CENT, feed.CENT))
        self.assertGreater(row["at_deposit"]["margins"]["TOTAL"], 0)
        self.assertEqual(row["previous_cent"]["violations"], {"TOTAL": -9_010_000})

    def test_required_exit_and_missing_fill_are_separate_from_funding(self):
        s = _state(9 * feed.USD, {"TEST_A": 100}, [])
        row = funding(s, "exit", 100, {})
        self.assertEqual(row["status"], "PASS")
        self.assertFalse(row["exit_ok"])
        self.assertEqual(row["deposit"], 90_000)
        self.assertFalse(feed.evaluate(s, "exit", 100, {}, row["deposit"])["ok"])

        sold = funding(s, "exit", 100, {"TEST_A": 1})
        self.assertTrue(sold["exit_ok"])
        self.assertEqual(sold["deposit"], 0)
        self.assertEqual(sold["binding"], [])
        self.assertIsNone(sold["previous_cent"])
        self.assertEqual(sold["at_deposit"]["cash"], s["cash"])
        self.assertEqual(funding(s, "exit", 100, None)["status"], "UNKNOWN")
        with self.assertRaisesRegex(ValueError, "^STOP"):
            funding(s, "exit", True, {})


if __name__ == "__main__":
    unittest.main()
