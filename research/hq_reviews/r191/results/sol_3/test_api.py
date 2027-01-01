"""Авторские проверки общего знаменателя и денежного шага"""

from copy import deepcopy
from decimal import Decimal as D
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r191 import feed
from r191.results.sol_3.api import reserve, study


def _rows(*navs):
    return [
        {
            "version": "R19", "book": "H", "regime": i, "weight": weight,
            "status": "UNKNOWN" if nav is None else "PASS",
            "nav_usd": None if nav is None else D(nav),
        }
        for i, (nav, weight) in enumerate(zip(navs, feed.WEIGHTS, strict=True))
    ]


class ReserveTests(unittest.TestCase):
    def test_published_minima_and_common_denominator(self):
        r = study()
        for book, extra, loss in (
            ("H", "17736.87", "29434.215832"),
            ("B", "10162.82", "27540.704166"),
        ):
            with self.subTest(book=book):
                row = r[book]
                self.assertEqual(row["status"], "PASS")
                self.assertEqual(D(row["reserve_usd"]), D(extra))
                self.assertEqual(D(row["max_loss_usd"]), D(loss))
                self.assertLessEqual(D(row["loss_fraction"]), D("0.25"))
                self.assertGreater(D(row["previous_fraction"]), D("0.25"))
                self.assertLess(D(row["mean_profit_usd"]), 0)
                self.assertFalse(row["finite_better_than_cash"])

        common = r["common"]
        self.assertEqual(common["status"], "PASS")
        self.assertEqual(D(common["reserve_usd"]), D("17736.87"))
        self.assertEqual(D(common["total_usd"]), D("117736.87"))
        self.assertEqual(D(common["min_b_minus_h_usd"]), D("1605.998611"))
        self.assertEqual(D(common["B_log_bp"]).quantize(D("0.000000000001")), D("-274.907466613634"))
        self.assertEqual(D(common["B_minus_H_log_bp"]).quantize(D("0.000000000001")), D("317.577321790386"))
        self.assertLess(D(common["H_log_bp"]), D(common["B_log_bp"]))
        self.assertLess(D(common["B_log_bp"]), D(common["cash_log_bp"]))
        self.assertEqual((r["M"]["status"], r["M"]["known_regimes"], r["M"]["reserve_usd"]),
                         ("UNKNOWN", 0, None))

    def test_limit_is_inclusive_and_zero_reserve_has_no_previous_cent(self):
        tied = reserve(_rows(70000, 100000, 110000))
        self.assertEqual(D(tied["reserve_usd"]), 20000)
        self.assertEqual(D(tied["loss_fraction"]), D("0.25"))
        self.assertGreater(D(tied["previous_fraction"]), D("0.25"))
        already_safe = reserve(_rows(75000, 100000, 100000))
        self.assertEqual(D(already_safe["reserve_usd"]), 0)
        self.assertEqual(D(already_safe["loss_fraction"]), D("0.25"))
        self.assertIsNone(already_safe["previous_fraction"])

    def test_positive_mean_can_require_more_than_the_risk_reserve(self):
        rows = _rows(60000, 100000, 110100)
        saved = deepcopy(rows)
        result = reserve(rows)
        self.assertGreater(D(result["mean_profit_usd"]), 0)
        self.assertLess(D(result["log_bp"]), 0)
        self.assertTrue(result["finite_better_than_cash"])
        self.assertEqual(rows, saved)

    def test_partial_book_keeps_only_a_lower_bound_and_versions_stay_separate(self):
        partial = reserve(_rows(70000, None, None))
        self.assertEqual((partial["status"], partial["known_regimes"]), ("UNKNOWN", 1))
        self.assertEqual(D(partial["reserve_lower_bound_usd"]), 20000)
        self.assertIsNone(partial["reserve_usd"])
        self.assertIsNone(partial["log_bp"])

        wrong = _rows(70000, 100000, 110000)
        wrong[0]["version"] = "R77"
        with self.assertRaisesRegex(ValueError, "^STOP version"):
            reserve(wrong)


if __name__ == "__main__":
    unittest.main()
