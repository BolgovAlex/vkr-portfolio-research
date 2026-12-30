"""Авторские проверки изолированного расчета прав"""

import unittest
from copy import deepcopy
from fractions import Fraction

from api import accruals


def day(when="2019-02-13", model="B"):
    return dict(year="2019", model=model, date=when)


def action(issue, rate, due, when="2019-02-13", **fields):
    return dict(issue=issue, date=when, rate=rate, due=due, **fields)


class AccrualTests(unittest.TestCase):
    def test_incoming_shares_even_on_a_split_and_sale(self):
        calendar = [day()]
        inventory = [{**day(), "prior": {"137": 9}, "positions": {}}]
        actions = [action("137", "3/10", "2019-03-01", split="2")]
        before = deepcopy((calendar, inventory, actions))
        row, = accruals(calendar, inventory, actions)
        self.assertEqual(row["claims"], {"137": Fraction(27, 10)})
        self.assertEqual(row["earned"], Fraction(27, 10))
        self.assertEqual(row["due"], {"137": "2019-03-01"})
        self.assertEqual((calendar, inventory, actions), before)

    def test_no_incoming_shares_even_with_a_purchase_and_uncovered_zero(self):
        row, = accruals(
            [day()], [{**day(), "prior": {"274": 0}, "positions": {"137": 12}}],
            [action("137", "3/10", "2019-03-01")],
        )
        self.assertEqual(row["claims"], {})
        self.assertEqual(row["due"], {})
        self.assertEqual(row["missing"], [])
        self.assertEqual(row["earned"], Fraction(0))

    def test_local_unknown_preserves_known_amount_and_known_dates(self):
        rows = [action("10", "1/2", "UNKNOWN"), action("20", "UNKNOWN", "2019-06-07"),
                action("30", "1", "2019-06-07"), action("40", "", "")]
        inventory = [{**day(), "prior": {"10": 3, "20": 8, "30": None, "40": None, "50": 2}}]
        row, = accruals([day()], inventory, rows)
        self.assertEqual(row["known_earned"], Fraction(3, 2))
        self.assertIsNone(row["earned"])
        self.assertEqual(row["claims"], {"10": Fraction(3, 2), "20": None, "30": None, "50": None})
        self.assertEqual(row["due"], {"10": None, "20": "2019-06-07", "30": "2019-06-07", "50": None})
        self.assertEqual(row["missing"], ["20", "30", "50"])

    def test_future_due_is_kept_and_later_session_rejected(self):
        i = [{**day(), "prior": {"10": 3, "20": 4}}]
        actions = [action("10", "1/100", "2020-01-03"), action("20", "1/2", "AFTER_WINDOW")]
        row, = accruals([day()], i, actions)
        self.assertEqual(row["earned"], Fraction(203, 100))
        self.assertEqual(row["due"], {"10": "2020-01-03", "20": None})
        self.assertEqual(row["missing"], [])
        later = action("20", "5", "2020-01-03", when="2019-02-14")
        with self.assertRaisesRegex(ValueError, "ACTION_KEY"):
            accruals([day()], i, [*actions, later])

    def test_inconsistent_books_and_duplicates_rejected(self):
        key = day()
        stock = {**key, "prior": {"137": 1}}
        event = action("137", "3/10", "2019-03-01")
        cases = [
            ([key, day(model="H")], [stock], [event], "MIXED_CALENDAR_BOOKS"),
            ([key, key], [stock], [event], "CALENDAR_KEY"),
            ([key], [stock, stock], [event], "INVENTORY_KEY"),
            ([key], [{**stock, "model": "H"}], [event], "INVENTORY_KEY"),
            ([key], [], [event], "INVENTORY_MISSING_CALENDAR_DATE"),
            ([key], [stock], [event, event], "ACTION_KEY"),
        ]
        for calendar, inventory, actions, reason in cases:
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                accruals(calendar, inventory, actions)

    def test_rejects_bad_quantities_and_rates(self):
        for quantity in (-1, 1.5, True, "2"):
            with self.subTest(quantity=quantity), self.assertRaisesRegex(ValueError, "PRIOR_QUANTITY"):
                accruals([day()], [{**day(), "prior": {"137": quantity}}], [])
        for rate in ("-1/4", "1/0", "not USD", True):
            with self.subTest(rate=rate), self.assertRaisesRegex(ValueError, "RATE|AMOUNT|FIELDS"):
                accruals([day()], [{**day(), "prior": {"137": 2}}], [action("137", rate, "2019-03-01")])
