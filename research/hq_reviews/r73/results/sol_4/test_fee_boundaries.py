"""Авторские проверки аналитических границ R73"""

from fractions import Fraction
import unittest

from fee_boundaries import fee_boundaries


class FeeBoundariesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        result = fee_boundaries()
        cls.summary = result["summary"]
        cls.price_by_key = {
            (row["mark_cents"], row["side"], row["bp"]): row
            for row in result["rows"]["price_boundaries.csv"]
        }
        cls.reserve_by_key = {
            (row["bp"], row["cash_case"], row["price_case"]): row
            for row in result["rows"]["reserve_frontier.csv"]
        }
        cls.mixed_rows = result["rows"]["fee_in_limit_counterexamples.csv"]

    def test_rounding_limits_do_not_exceed_five_percent_band(self):
        for mark, buy, sell in ((200, 210, 190), (2000, 2100, 1900), (20000, 21000, 19000),
                                (203, 213, 193), (1997, 2096, 1898)):
            for rate in (3, 10):
                for side, expected, direction in (("BUY", buy, 1), ("SELL", sell, -1)):
                    with self.subTest(mark=mark, rate=rate, side=side):
                        row = self.price_by_key[(mark, side, rate)]
                        self.assertEqual(row["limit_cents"], expected)
                        self.assertEqual(row["first_outside_limit_cents"], expected + direction)
                        self.assertLessEqual(row["adverse_move_bp_of_mark"], 500)
                        first_outside_move = abs(expected + direction - mark) * Fraction(10_000, mark)
                        self.assertGreater(first_outside_move, 500)
        self.assertEqual(self.price_by_key[(203, "BUY", 3)]["adverse_move_bp_of_mark"],
                         Fraction(100_000, 203))
        self.assertEqual(self.price_by_key[(1997, "SELL", 10)]["adverse_move_bp_of_mark"],
                         Fraction(990_000, 1997))

    def test_cash_flow_at_limit_equals_decomposed_loss_for_both_sides(self):
        for (mark, side, rate), row in self.price_by_key.items():
            with self.subTest(mark=mark, side=side, rate=rate):
                direction = 1 if side == "BUY" else -1
                reference = Fraction(mark, 100)
                commission = row["limit_usd"] * Fraction(rate, 10_000)
                effective = row["limit_usd"] + direction * commission
                direct_bp = direction * (effective / reference - 1) * 10_000
                self.assertEqual(row["effective_price_usd_per_share"], effective)
                self.assertEqual(row["fee_at_limit_usd_per_share"], commission)
                self.assertEqual(row["all_in_adverse_bp_of_mark"], direct_bp)
                self.assertEqual(row["additive_adverse_bp_of_mark"] + row["cross_term_bp_of_mark"],
                                 direct_bp)
                self.assertEqual(row["additive_minus_exact_bp_of_mark"], -row["cross_term_bp_of_mark"])

    def test_equal_five_percent_move_can_have_different_tick_counts(self):
        for rate in (3, 10):
            for side in ("BUY", "SELL"):
                rows = [self.price_by_key[(mark, side, rate)] for mark in (200, 2000, 20000)]
                self.assertEqual([row["adverse_move_ticks"] for row in rows], [10, 100, 1000])
                self.assertEqual({row["adverse_move_pct_of_mark"] for row in rows}, {5})
                self.assertEqual(len({row["all_in_adverse_pct_of_mark"] for row in rows}), 1)
        self.assertEqual(self.price_by_key[(2000, "BUY", 10)]["all_in_adverse_pct_of_mark"],
                         Fraction(1021, 200))
        self.assertEqual(self.price_by_key[(2000, "SELL", 10)]["all_in_adverse_pct_of_mark"],
                         Fraction(1019, 200))

    def test_open_or_locked_right_does_not_increase_cash_and_available_right_touches(self):
        self.assertEqual(self.summary["reserve_by_bp_micro"], {"3": 1_050_315_000, "10": 1_051_050_000})
        self.assertEqual(self.summary["common_reserve_micro"], 1_051_050_000)
        for state in ("OPEN_RIGHT", "PAID_LOCKED_RIGHT"):
            exercise = self.reserve_by_key[(10, state, "AT_SIGNAL_MARK")]
            self.assertEqual(exercise["reserve_margin_micro"], -550_000)
            self.assertEqual(exercise["cash_capped_shares"], 9)
            self.assertEqual(exercise["first_binding_stage"], "RESERVE")
            self.assertIsNone(exercise["fee_micro"])
        exercise = self.reserve_by_key[(10, "AVAILABLE_RIGHT", "AT_SIGNAL_MARK")]
        self.assertEqual(exercise["reserve_margin_micro"], 0)
        self.assertEqual(exercise["cash_capped_shares"], 10)
        self.assertEqual(exercise["filled"], 10)
        self.assertEqual(exercise["fee_micro"], 1_000_000)
        self.assertEqual(exercise["paid_usd"], 1001)
        self.assertEqual(exercise["paid_pct_initial"], Fraction(1001, 1000))

    def test_own_reserve_uses_exact_microdollar_boundary_before_price_check(self):
        for rate in (3, 10):
            for label, margin in (("BELOW", -1), ("EQUAL", 0), ("ABOVE", 1)):
                for price_case in ("AT_LIMIT", "ABOVE_LIMIT_ONE_TICK"):
                    with self.subTest(rate=rate, label=label, price_case=price_case):
                        row = self.reserve_by_key[(rate, f"OWN_RESERVE_{label}", price_case)]
                        self.assertEqual(row["reserve_margin_micro"], margin)
                        if margin < 0:
                            self.assertEqual(row["first_binding_stage"], "RESERVE")
                            self.assertEqual(row["limit_check_status"], "NOT_REACHED")
                            self.assertIsNone(row["filled"])
                        elif price_case == "AT_LIMIT":
                            self.assertEqual(row["filled"], 10)
                            self.assertEqual(row["fee_micro"], 105_000 * rate)
                        else:
                            self.assertEqual(row["first_binding_stage"], "LIMIT")
                            self.assertEqual(row["filled"], 0)
                            self.assertEqual(row["gross_micro"], 0)
                            self.assertEqual(row["fee_micro"], 0)

    def test_common_reserve_identifies_which_condition_binds_first(self):
        low = self.reserve_by_key[(3, "COMMON_RESERVE_BELOW", "ABOVE_LIMIT_ONE_TICK")]
        high = self.reserve_by_key[(10, "COMMON_RESERVE_BELOW", "ABOVE_LIMIT_ONE_TICK")]
        self.assertEqual((low["first_binding_stage"], high["first_binding_stage"]), ("LIMIT", "RESERVE"))
        for rate in (3, 10):
            exact = self.reserve_by_key[(rate, "COMMON_RESERVE_EQUAL", "AT_LIMIT")]
            self.assertEqual(exact["filled"], 10)

    def test_mixing_fee_with_limit_rejects_an_admissible_exact_touch(self):
        self.assertEqual(len(self.mixed_rows), 4)
        for row in self.mixed_rows:
            self.assertEqual(row["close_cents"], row["limit_cents"])
            self.assertTrue(row["nominal_limit_accepts"])
            self.assertFalse(row["fee_in_limit_would_accept"])
        prices = {(row["side"], row["bp"]): row["effective_price_usd_per_share"] for row in self.mixed_rows}
        self.assertEqual(prices["BUY", 10], Fraction("105.105"))
        self.assertEqual(prices["SELL", 10], Fraction("94.905"))


if __name__ == "__main__":
    unittest.main()
