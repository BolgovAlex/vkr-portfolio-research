"""Границы доли покрывающей выручки и отдельная оплата выхода"""

import unittest

from api import cash
from run import _difference, _protected


class CashTests(unittest.TestCase):
    def test_exact_zero_full_proceeds_and_failure(self):
        row = dict(c=(0.50, 0.0), e=0.25,
                   goals={"zero": (0.50, 0.25), "one": (0.50, 0.50),
                          "impossible": (0.50, 0.50 + 2 ** -20)})
        self.assertEqual(cash(row, "zero", 0.0, 0.0),
                         dict(initial=0.25, required=0.25, proceeds=0.25, fraction=0.0))
        self.assertEqual(cash(row, "one", 0.0, 0.0)["fraction"], 1.0)
        self.assertIsNone(cash(row, "impossible", 0.0, 0.0)["fraction"])

    def test_both_price_sides_change_but_the_nominals_stay(self):
        row = dict(c=(0.30, 0.30, 0.0), e=0.15,
                   goals={"hist": (0.15, 0.30, 0.34), "equal": (0.30, 0.15, 0.34)})
        original = cash(row, "hist", 0.0003, 0.0)
        stress = cash(row, "hist", 0.001, 0.001)
        self.assertEqual(stress, cash(row, "equal", 0.001, 0.001))
        self.assertAlmostEqual(original["initial"], 0.25)
        self.assertAlmostEqual(original["required"], 0.340102)
        self.assertAlmostEqual(original["proceeds"], 0.29991)
        self.assertAlmostEqual(stress["required"], 0.34068034)
        self.assertAlmostEqual(stress["proceeds"], 0.2994003)
        self.assertAlmostEqual(stress["fraction"], (0.34068034 - 0.25) / 0.2994003)
        self.assertGreater(stress["fraction"], original["fraction"])

    def test_no_sales_and_a_cash_exit(self):
        empty = dict(c=(), e=0.8, goals={"base": ()})
        z = cash(empty, "base", 0.001, 0.001)
        self.assertAlmostEqual(z["initial"], 0.2)
        self.assertAlmostEqual(z["proceeds"], 0.8 * 0.998001)
        self.assertEqual(z["fraction"], 0.0)
        row = dict(c=(0.75, 0.0), e=0.0,
                   goals={"funded": (0.75, 0.125), "short": (0.75, 0.25)})
        self.assertEqual(cash(row, "funded", 0.001, 0.0)["fraction"], 0.0)
        self.assertIsNone(cash(row, "short", 0.001, 0.0)["fraction"])


class DisclosureTests(unittest.TestCase):
    def test_difference_with_few_dates_stays_private(self):
        base = tuple(i / 1000 for i in range(1, 8))
        stress = base[:-1] + (base[-1] + 0.001,)
        self.assertFalse(_protected({"gap": base}))
        self.assertFalse(_protected({"gap": stress}))
        self.assertTrue(_protected({"gap": _difference(stress, base)}))


if __name__ == "__main__":
    unittest.main()
