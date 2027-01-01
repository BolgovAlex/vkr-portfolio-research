"""Авторские проверки сроков, сумм и денежных границ подачи"""

from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r176 import feed
from r176.results.sol_3.api import settle, study


class SettlementTests(unittest.TestCase):
    def test_calendar_moves_cash_and_rights_at_their_due_stage(self):
        for early in (True, False):
            with self.subTest(early=early):
                state = feed.first(40)["state"]
                original = deepcopy(state)
                before = settle(state, "before", early)
                self.assertEqual(before["cash"] - state["cash"], 23_976 * feed.UNIT if early else 0)
                self.assertEqual(before["due"]["div_A"], 100 * feed.UNIT)
                self.assertEqual(before["qty"]["A"], 0)
                self.assertEqual(state, original)
                self.assertIsNot(before["due"], state["due"])

                before_m, prices, order = feed.before_m(40, early, 0)
                size = feed.submit(before_m, order)
                fill = feed.execute(order, size, dict(price=order["limit"], size=size))
                bought = feed.book(before_m, fill)
                second = settle(bought, "after", early)
                third = settle(second, "third", early)
                self.assertEqual(second["cash"] - bought["cash"], (100 if early else 24_076) * feed.UNIT)
                self.assertEqual(second["due"], {"div_I": 40 * feed.UNIT})
                self.assertEqual(second["paid"], ["sale_A", "sale_B", "sale_C", "div_A"])
                self.assertEqual(third["cash"] - second["cash"], 40 * feed.UNIT)
                self.assertEqual(third["due"], {})
                self.assertEqual(third["paid"], [*second["paid"], "div_I"])
                self.assertEqual(third["qty"], bought["qty"])
                self.assertEqual(third["fees"], bought["fees"])
                self.assertEqual(feed.nav(bought, prices), feed.nav(second, feed.old.marks(2)))
                self.assertEqual(feed.nav(second, feed.old.marks(2)), feed.nav(third, feed.old.marks(2)))

    def test_inconsistent_regime_and_lost_or_changed_rights_are_rejected(self):
        initial = feed.first(40)["state"]
        before = settle(initial, "before", True)
        with self.assertRaises(ValueError):
            settle(before, "after", False)
        with self.assertRaises(ValueError):
            settle(initial, "after", True)
        with self.assertRaises(ValueError):
            settle(before, "before", True)
        with self.assertRaises(ValueError):
            settle(initial, "before", 1)

        for right in ("sale_B", "div_A"):
            with self.subTest(right=right):
                damaged = deepcopy(initial)
                damaged["due"][right] += 1
                saved = deepcopy(damaged)
                with self.assertRaises(ValueError):
                    settle(damaged, "before", False)
                self.assertEqual(damaged, saved)
                del damaged["due"][right]
                with self.assertRaises(ValueError):
                    settle(damaged, "after", False)

    def test_zero_right_is_due_and_can_be_paid_once(self):
        initial = feed.first(0)["state"]
        second = settle(settle(initial, "before", False), "after", False)
        self.assertEqual(second["due"], {"div_I": 0})
        third = settle(second, "third", False)
        self.assertEqual(third, settle(second, "third", True))
        self.assertEqual(third["cash"], second["cash"])
        self.assertEqual(third["paid"][-1], "div_I")
        with self.assertRaises(ValueError):
            settle(third, "third", False)
        with self.assertRaises(ValueError):
            settle(second, "after", False)
        for damaged in ({}, {"div_I": 1}, {"div_I": False}):
            with self.subTest(damaged=damaged), self.assertRaises(ValueError):
                settle(dict(second, due=damaged), "third", False)

    def test_counterfactual_counts_and_purchase_cap(self):
        self.assertEqual(
            study(),
            dict(
                early_late_cash_gap=23_976 * feed.UNIT,
                unpaid_A=100 * feed.UNIT,
                wrong_purchase_counts=[41, 41, 41, 44],
                primary_I_claim=[40 * feed.UNIT, 40 * feed.UNIT, 80 * feed.UNIT, 80 * feed.UNIT],
            ),
        )
        for k, bp, correct in ((39, 0, 79), (40, 0, 78), (36, 100, 79), (37, 100, 78)):
            with self.subTest(k=k, bp=bp):
                state, _, order = feed.before_m(k, False, bp)
                inflated = dict(state, cash=state["cash"] + state["due"]["div_A"])
                self.assertEqual(feed.submit(state, order), correct)
                self.assertEqual(feed.submit(inflated, order), 79)


if __name__ == "__main__":
    unittest.main()
