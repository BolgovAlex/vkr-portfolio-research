import sys
import unittest
from copy import deepcopy
from decimal import Decimal
from fractions import Fraction
from math import prod
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from api import _decomposition, describe, profile
from r197 import feed


def outcome(start, years, left, right, ready=12):
    return feed.Outcome(
        years, f"{start}-12-31", f"{start + years}-12-31", ready,
        {"B": Fraction(left), "H": Fraction(right)},
    )


class ProfileTests(unittest.TestCase):
    def test_exact_mean_and_log_can_prefer_different_books(self):
        samples = (outcome(1996, 1, 200000, 100000), outcome(1997, 1, 40000, 100000))
        before = deepcopy(samples)
        r = profile(samples, "B", "H")
        self.assertEqual(samples, before)
        self.assertEqual(r["n"], 2)
        self.assertEqual((r["sum_left"], r["sum_right"], r["mean_delta"]), ("240000", "200000", "20000"))
        self.assertEqual((r["growth_ratio"], r["log_sign"], r["mean_sign"]), ("4/5", -1, 1))
        self.assertAlmostEqual(Decimal(r["log_bp"]), 5000 * Decimal("0.8").ln())
        text = describe(r, "B", "H", 1, 50000)
        self.assertIn("60 000,00 USD", text)
        self.assertIn("впереди B на 10 000,00 USD", text)
        self.assertIn("логарифмическому росту впереди H", text)
        self.assertNotIn("..", text)

    def test_overlap_product_uses_annual_multiplicities(self):
        annual = dict(zip(range(1997, 2003), map(Fraction, ("4/3", "1/2", "1", "1", "2", "3/2"))))
        windows = tuple(outcome(
            start, 5, 100000 * prod(annual[y] for y in range(start + 1, start + 6)), 100000
        ) for start in (1996, 1997))
        r = profile(windows, "B", "H")
        weights = [r["multiplicity"][str(y)] for y in range(1997, 2003)]
        self.assertEqual(weights, [1, 2, 2, 2, 2, 1])
        self.assertEqual(r["growth_ratio"], "2")
        log_by_weight = _decomposition(r, annual)
        self.assertEqual(Decimal(log_by_weight["2"]), 0)
        self.assertEqual(Decimal(log_by_weight["1"]), Decimal(r["log_bp"]))

    def test_idle_and_zero_change_with_ready_are_distinct(self):
        samples = (outcome(2000, 1, 100000, 100000, 0), outcome(2001, 1, 100000, 100000))
        r = profile(samples, "B", "H")
        self.assertEqual((r["idle"], r["distinct_left"], r["distinct_right"]), (1, 1, 1))
        self.assertEqual((r["at_initial"]["both_with_ready"], r["at_initial"]["both_without_ready"]), (1, 1))
        self.assertEqual((r["mean_delta"], r["growth_ratio"]), ("0", "1"))

    def test_sign_survives_rounding_below_one_cent(self):
        r = profile((outcome(1996, 1, 100000 + Fraction(1, 10**80), 100000),), "B", "H")
        self.assertEqual((r["mean_sign"], r["log_sign"]), (1, 1))
        description = describe(r, "B", "H", 1, 1)
        self.assertIn("итоговой сумме впереди B меньше чем на 0,01 USD", description)
        self.assertIn("росту впереди B меньше чем на 0,01 б.п.", description)

    def test_empty_unknown_and_invalid_input_are_distinct(self):
        r = profile((), "B", "H")
        self.assertEqual((r["status"], r["n"], r["mean_delta"]), ("UNKNOWN", 0, None))
        self.assertIn("результат неизвестен", describe(r, "B", "H", 10, 50000))
        with self.assertRaisesRegex(ValueError, "^STOP$"):
            describe(r, "B", "H", 10, True)
        with self.assertRaisesRegex(ValueError, "^STOP$"):
            profile((outcome(1996, 1, 0, 100000),), "B", "H")
        with self.assertRaisesRegex(ValueError, "^STOP$"):
            profile((outcome(1997, 1, 100000, 100000), outcome(1996, 1, 100000, 100000)), "B", "H")


if __name__ == "__main__":
    unittest.main()
