import unittest
from fractions import Fraction
from math import ceil, floor

from sensitivity import INITIAL_REFUSAL, NEW_REFUSAL, PASS, bounds_for_group, possible_outcomes


def key(mark, close):
    return {"mark_cents": mark, "close_cents": close}


def reference_outcome(mark, close, side, t):
    if side == "buy":
        limit = floor(Fraction(21, 20) * mark)
        after = ceil(close * (1 + Fraction(t, 10_000)))
        initial, surviving = close <= limit, after <= limit
    else:
        limit = ceil(Fraction(19, 20) * mark)
        after = floor(close * (1 - Fraction(t, 10_000)))
        initial, surviving = close >= limit, after >= limit and after > 0
    if not initial:
        return INITIAL_REFUSAL
    return PASS if surviving else NEW_REFUSAL


class SensitivityTests(unittest.TestCase):
    def test_known_prices_distinguish_initial_refusal_and_touch(self):
        for side, limit, refused in (("buy", 105, 106), ("sell", 95, 94)):
            with self.subTest(side=side):
                self.assertEqual(possible_outcomes(100, limit, side, 0), {PASS})
                self.assertEqual(possible_outcomes(100, limit, side, 1), {NEW_REFUSAL})
                self.assertEqual(possible_outcomes(100, refused, side, 100), {INITIAL_REFUSAL})
                self.assertEqual(possible_outcomes(100, None, side, 10), {INITIAL_REFUSAL, PASS, NEW_REFUSAL})

    def test_unreachable_buy_limit_can_preserve_a_one_tick_move(self):
        self.assertEqual(possible_outcomes(None, 20, "buy", 1), {INITIAL_REFUSAL, PASS})
        self.assertEqual(possible_outcomes(None, 21, "buy", 1), {INITIAL_REFUSAL, PASS, NEW_REFUSAL})
        self.assertEqual(possible_outcomes(None, 20, "sell", 1), {INITIAL_REFUSAL, PASS, NEW_REFUSAL})

    def test_nonpositive_sell_tick_is_not_executable(self):
        self.assertEqual(possible_outcomes(1, 1, "sell", 1), {NEW_REFUSAL})
        self.assertEqual(possible_outcomes(None, 1, "sell", 1), {INITIAL_REFUSAL, NEW_REFUSAL})
        self.assertEqual(possible_outcomes(1, None, "sell", 1), {PASS, NEW_REFUSAL})
        result = bounds_for_group([key(None, 1)], "sell", 1)
        self.assertTrue(result["empty_initial_pass_possible"])
        self.assertEqual(result["fraction_among_initial_pass_lower"], 1)
        self.assertEqual(result["initial_pass_lower_initial_passes"], 1)

    def test_attained_count_bounds_on_both_denominators(self):
        group = [key(100, 104), key(100, 105), key(100, 106), key(None, 20), key(100, None)]
        result = bounds_for_group(group, "buy", 1)
        self.assertEqual((result["total"], result["known"], result["unknown"]), (5, 3, 2))
        self.assertEqual((result["initial_pass_known"], result["initial_refusal_known"], result["new_refusal_known"]), (2, 1, 1))
        self.assertEqual(result["fraction_among_all_lower"], Fraction(1, 5))
        self.assertEqual(result["fraction_among_all_upper"], Fraction(2, 5))
        self.assertEqual(result["fraction_among_initial_pass_known"], Fraction(1, 2))
        self.assertEqual(result["fraction_among_initial_pass_lower"], Fraction(1, 4))
        self.assertEqual(result["fraction_among_initial_pass_upper"], Fraction(2, 3))
        self.assertEqual((result["initial_pass_lower_new_refusals"], result["initial_pass_lower_initial_passes"]), (1, 4))
        self.assertEqual((result["initial_pass_upper_new_refusals"], result["initial_pass_upper_initial_passes"]), (2, 3))
        self.assertFalse(result["empty_initial_pass_possible"])

    def test_zero_shift_and_empty_denominator(self):
        at_zero = bounds_for_group([key(None, None)], "buy", 0)
        self.assertEqual(at_zero["fraction_among_all_upper"], 0)
        self.assertEqual(at_zero["fraction_among_initial_pass_upper"], 0)
        self.assertIsNone(at_zero["fraction_among_initial_pass_known"])
        self.assertTrue(at_zero["empty_initial_pass_possible"])
        no_pass = bounds_for_group([key(100, 106)], "buy", 1)
        self.assertIsNone(no_pass["fraction_among_initial_pass_upper"])
        self.assertIsNone(bounds_for_group([], "sell", 0)["fraction_among_all_upper"])

    def test_partial_price_formulas_match_small_independent_enumeration(self):
        for side in ("buy", "sell"):
            for t in (0, 1, 10, 100):
                for fixed in range(1, 46):
                    for p_known in (True, False):
                        with self.subTest(side=side, t=t, fixed=fixed, p_known=p_known):
                            expected = {
                                reference_outcome(fixed, omitted, side, t) if p_known else
                                reference_outcome(omitted, fixed, side, t)
                                for omitted in range(1, 121)
                            }
                            actual = possible_outcomes(fixed, None, side, t) if p_known else possible_outcomes(None, fixed, side, t)
                            self.assertEqual(actual, expected)


if __name__ == "__main__":
    unittest.main()
