import unittest
from fractions import Fraction

from ladder import minimum_first_depth, walk


class LadderTests(unittest.TestCase):
    def test_buy_fills_cheapest_available_lots_and_decomposes_cost(self):
        result = walk("buy", 35, 10000, 10004, 5)
        self.assertEqual(result["reason"], "FULL_AFTER_WALK")
        self.assertEqual(result["filled"], 35)
        self.assertEqual(result["unfilled"], 0)
        self.assertEqual(result["eligible_capacity"], 50)
        self.assertEqual(result["vwap_cents"], 10000 + Fraction(90, 35))
        self.assertEqual(result["notional_cents"], 350090)
        self.assertEqual(result["fee_micro"], 1050270)
        self.assertEqual(result["first_level_cents"], 35)
        self.assertEqual(result["best_loss_cents"], 55)
        self.assertEqual(result["close_loss_cents"], 90)
        self.assertEqual([row["filled"] for row in result["levels"]], [5, 10, 15, 5, 0])
        self.assertEqual([row["within_limit"] for row in result["levels"]], [True] * 4 + [False])

    def test_sell_partial_includes_limit_equality_and_has_positive_adverse_cost(self):
        result = walk("sell", 80, 10000, 9998, 5)
        self.assertEqual(result["reason"], "LIMIT_EXHAUSTED")
        self.assertEqual(result["filled"], 15)
        self.assertEqual(result["unfilled"], 65)
        self.assertEqual(result["vwap_cents"], Fraction(29995, 3))
        self.assertEqual(result["notional_cents"], 149975)
        self.assertEqual(result["fee_micro"], 449925)
        self.assertEqual(result["first_level_cents"], 15)
        self.assertEqual(result["best_loss_cents"], 10)
        self.assertEqual(result["close_loss_cents"], 25)
        self.assertEqual(result["eligible_capacity"], 15)

    def test_missing_quote_and_proven_refusal_have_distinct_status(self):
        unknown = walk("sell", 20, None, 10001, 5)
        refusal = walk("sell", 20, 10000, 10001, 5)
        first_tier = walk("sell", 20, 10000, 10000, 5)
        self.assertEqual(unknown["status"], "UNKNOWN")
        self.assertEqual(unknown["reason"], "MISSING_CLOSE")
        self.assertIsNone(unknown["filled"])
        self.assertIsNone(unknown["close_loss_cents"])
        self.assertEqual(refusal["reason"], "CLOSE_OUTSIDE_LIMIT")
        self.assertEqual(first_tier["reason"], "FIRST_LEVEL_OUTSIDE_LIMIT")
        for rejected in (refusal, first_tier):
            self.assertEqual(rejected["status"], "OK")
            self.assertEqual(rejected["filled"], 0)
            self.assertEqual(rejected["unfilled"], 20)
            self.assertEqual(rejected["notional_cents"], 0)
            self.assertIsNone(rejected["vwap_cents"])

    def test_lower_vwap_cost_may_come_with_larger_residual(self):
        restricted = walk("sell", 100, 10000, 9999, 5)
        open_levels = walk("sell", 100, 10000, 9995, 5)
        self.assertEqual(restricted["reason"], "LIMIT_EXHAUSTED")
        self.assertEqual(open_levels["reason"], "DEPTH_EXHAUSTED")
        self.assertEqual((restricted["filled"], open_levels["filled"]), (5, 75))
        self.assertEqual((restricted["unfilled"], open_levels["unfilled"]), (95, 25))
        self.assertLess(10000 - restricted["vwap_cents"], 10000 - open_levels["vwap_cents"])

    def test_fractional_limit_and_rounded_limit_agree_on_integer_prices(self):
        for side, exact, rounded in (
            ("buy", Fraction(20005, 2), 10002),
            ("sell", Fraction(19995, 2), 9998),
        ):
            with self.subTest(side=side):
                self.assertEqual(walk(side, 40, 10000, exact, 5), walk(side, 40, 10000, rounded, 5))
        self.assertEqual(walk("buy", 5, 10000, 10001, 5)["reason"], "FULL_AT_FIRST_LEVEL")
        self.assertEqual(walk("buy", 5, 10000, 10000, 5)["reason"], "FIRST_LEVEL_OUTSIDE_LIMIT")

    def test_inverse_has_one_lot_witness_at_full_execution(self):
        result = minimum_first_depth("buy", 35, 10000, 10005, 5)
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["first_depth"], 13)
        self.assertEqual(result["loss_cents_per_share"], Fraction(69, 35))
        self.assertEqual(result["previous_filled"], 35)
        self.assertEqual(result["previous_loss_cents_per_share"], Fraction(71, 35))

    def test_inverse_first_level_and_one_cent_boundaries(self):
        self.assertEqual(minimum_first_depth("sell", 10, 10000, 9998, 5)["first_depth"], 0)
        first_only = minimum_first_depth("sell", 10, 10000, 9999, 5)
        self.assertEqual(first_only["first_depth"], 10)
        self.assertEqual(first_only["previous_filled"], 9)
        self.assertEqual(minimum_first_depth("sell", 10, 10000, 9995, 5, 1)["first_depth"], 10)
        self.assertEqual(
            minimum_first_depth("sell", 10, 10000, 9995, 5, Fraction(99, 100))["status"], "INFEASIBLE"
        )
        self.assertEqual(minimum_first_depth("sell", 10, 10000, None, 5)["status"], "UNKNOWN")
        self.assertEqual(
            minimum_first_depth("sell", 10, 10000, 10000, 5)["reason"], "FIRST_LEVEL_OUTSIDE_LIMIT"
        )

    def test_inverse_matches_enumeration_with_independent_unit_lots(self):
        for side, sign in (("buy", 1), ("sell", -1)):
            for depth in (1, 2, 3):
                for margin in range(6):
                    for quantity in range(1, 13):
                        for bound in (1, Fraction(3, 2), 2, 3, 5):
                            later = [
                                level for level in range(2, margin + 1) for _ in range(level * depth)
                            ]
                            expected = None
                            for first_depth in range(quantity + 1):
                                first = [1] * first_depth if margin >= 1 else []
                                lots = (first + later)[:quantity]
                                if len(lots) == quantity and sum(lots) <= bound * quantity:
                                    expected = first_depth
                                    break
                            result = minimum_first_depth(side, quantity, 100, 100 + sign * margin, depth, bound)
                            self.assertEqual(result["first_depth"], expected)


if __name__ == "__main__":
    unittest.main()
