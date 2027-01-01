"""Авторские проверки платежей и точной денежной границы"""

from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r177 import feed
from r177.results.sol_3.api import payments, shortfall, study


class PaymentsTests(unittest.TestCase):
    def test_calendar_after_partial_purchase(self):
        for early in (True, False):
            with self.subTest(early=early):
                opening, prices = feed.opening(feed.prev.first(40), early)
                order = feed.prev.buys(100)[0]
                held, _ = feed.confirm(opening, order, 2, feed.prev.report(order, 1), [])
                original = deepcopy(held)
                result = payments(held, early)
                second, paid = result["second"], result["paid"]
                self.assertEqual(held, original)
                self.assertEqual(result["sales_credit"], 0 if early else 23_976 * feed.UNIT)
                self.assertEqual(result["dividend_A"], 100 * feed.UNIT)
                self.assertEqual(result["dividend_I"], 40 * feed.UNIT)
                self.assertEqual(held["qty"]["J"], 1)
                self.assertEqual(paid["qty"], held["qty"])
                self.assertEqual(paid["fees"], held["fees"])
                self.assertEqual(second["due"], {"div_I": 40 * feed.UNIT})
                self.assertEqual(paid["due"], {})
                self.assertEqual(second["cash"] - held["cash"], (100 if early else 24_076) * feed.UNIT)
                self.assertEqual(paid["cash"] - second["cash"], 40 * feed.UNIT)
                second_marks = feed.prev.old.marks(2)
                self.assertEqual(feed.prev.nav(second, second_marks), feed.prev.nav(held, prices))
                self.assertEqual(feed.prev.nav(paid, second_marks), feed.prev.nav(second, second_marks))

    def test_zero_right_tracked_and_repayment_stopped(self):
        opening, _ = feed.opening(feed.prev.first(0), False)
        result = payments(opening, False)
        second, paid = result["second"], result["paid"]
        self.assertEqual(second["due"], {"div_I": 0})
        self.assertEqual(paid["cash"], second["cash"])
        self.assertEqual(paid["paid"], ["sale_A", "sale_B", "sale_C", "div_A", "div_I"])
        with self.assertRaises(ValueError):
            payments(paid, False)
        with self.assertRaises(ValueError):
            payments(second, True)
        with self.assertRaises(ValueError):
            feed.settle(paid, "third", False)


class FundingTests(unittest.TestCase):
    def test_shortfall_includes_the_early_package_and_accepts_exact_cash(self):
        early, late = (feed.example(80, mode, 0, "near") for mode in (True, False))
        qty = feed.control(early)
        gap = 2_538_400_000
        self.assertGreater(sum(qty), late.max_count)
        self.assertEqual(shortfall(late, qty), gap)
        self.assertEqual(shortfall(replace(late, cash=late.cash + gap - 1), qty), 1)
        self.assertEqual(shortfall(replace(late, cash=late.cash + gap), qty), 0)
        self.assertEqual(shortfall(late, (0, 0, 0, 0)), 0)
        with self.assertRaises(ValueError):
            shortfall(late, (False, 0, 0, 0))

    def test_all_four_pairs(self):
        self.assertEqual(
            study(),
            dict(
                early_capacity=[319, 319, 304, 302],
                late_capacity=[318, 315, 278, 275],
                gap_micro=[35_900_000, 355_219_000, 2_538_400_000, 2_640_502_000],
                indivisible_sales=[1, 1, 1, 1],
            ),
        )


if __name__ == "__main__":
    unittest.main()
