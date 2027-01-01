"""Авторские проверки на состояниях TEST"""

from dataclasses import replace
from fractions import Fraction
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r160 import feed
from api import advance
from run import fill_result


def money(s):
    return int(Fraction(s) * feed.USD)


BOOKS = {s.name: s for s in feed.cases()}


def rotate_order(s):
    return feed.order(s, (1, 2, 2, 2, 2, 1, 1, 1, 0))


class AdvanceTests(unittest.TestCase):
    def test_wait_keeps_unfinished_sale_and_reports_limit(self):
        s = BOOKS["edge"]
        p = feed.order(s, (1, *s.qty[1:]))
        self.assertTrue(p.ok)
        next_book, ledger = advance(s, p, *feed.fills(p, "short_sale"))
        self.assertEqual(next_book.qty, (2, *s.qty[1:]))
        self.assertEqual(ledger["over_issues"], ("U1",))
        self.assertFalse(ledger["over_total"])
        self.assertEqual(ledger["debit"], 0)
        self.assertEqual(ledger["credit"], money("499.0005"))
        self.assertEqual(ledger["fee"], money("0.4995"))
        self.assertEqual(ledger["slip"], money("0.50"))
        self.assertEqual(ledger["free"], money("5408"))
        self.assertEqual(ledger["paid"], money("717"))
        self.assertEqual(ledger["new_rights"], money("2.40"))
        self.assertEqual(ledger["revaluation"], money("-0.40"))
        self.assertEqual(next_book.cash, money("6624.0005"))
        self.assertEqual(next_book.nav, money("10001.0005"))
        self.assertIs(feed.validate(next_book), next_book)

    def test_settlement_does_not_add_income_for_old_rights(self):
        s = BOOKS["delayed"]
        p = feed.order(s, feed.ZERO)
        next_book, ledger = advance(s, p, feed.ZERO, feed.ZERO)
        self.assertEqual(next_book.name, "delayed-next")
        self.assertEqual(next_book.qty, s.qty)
        self.assertEqual(next_book.pending, 0)
        self.assertEqual(ledger["paid"], money("3822"))
        self.assertEqual(next_book.cash, s.cash + s.pending + s.rights)
        self.assertEqual(ledger["nav_after"], s.nav)
        self.assertEqual(next_book.nav - s.nav, ledger["revaluation"] + ledger["new_rights"])
        self.assertEqual(next_book.rights, ledger["new_rights"])

    def test_missing_one_buy_changes_entitlement_by_half_a_dollar(self):
        s = BOOKS["rotate"]
        p = rotate_order(s)
        _, full = advance(s, p, *feed.fills(p, "full"))
        short = fill_result(s, p, "short_buy", feed.fills(p, "short_buy"))
        self.assertEqual(full["new_rights"] - short["ledger"]["new_rights"], money("0.50"))
        self.assertEqual(short["next_book"]["qty"][6], 0)
        self.assertEqual(short["ordered_qty_rights_nav_error"], money("0.50"))
        self.assertEqual(short["duplicate_old_rights_nav_error"], money("42"))

    def test_exact_purchase_cash_and_one_unit_short(self):
        s = BOOKS["rotate"]
        p = rotate_order(s)
        funded = replace(s, cash=p.debit, pending=s.pending + s.cash - p.debit)
        exact = feed.order(funded, p.q)
        self.assertTrue(exact.ok)
        _, ledger = advance(funded, exact, exact.sell, exact.buy)
        self.assertEqual(ledger["free"], 0)
        short = replace(funded, cash=funded.cash - 1, pending=funded.pending + 1)
        plan = feed.order(short, p.q)
        self.assertGreater(plan.credit + short.rights + short.pending, 1)
        with patch.object(feed, "following", side_effect=AssertionError("Рано открыт следующий сигнал")):
            with self.assertRaisesRegex(ValueError, "свободной кассы"):
                advance(short, plan, plan.sell, plan.buy)

    def test_current_sale_and_unsettled_rights_cannot_pay_for_front(self):
        s = BOOKS["delayed"]
        p = feed.order(s, feed.FRONT)
        self.assertLess(p.free, 0)
        self.assertGreater(p.free + p.credit, 0)
        self.assertGreater(p.free + s.pending + s.rights, 0)
        self.assertLessEqual(10 * p.largest, p.nav)
        with self.assertRaisesRegex(ValueError, "свободной кассы"):
            advance(s, p, p.sell, p.buy)

    def test_invalid_fills_never_open_following_input(self):
        s = BOOKS["rotate"]
        p = rotate_order(s)
        invalid = (
            (None, p.buy),
            (list(p.sell), p.buy),
            ((True,) + feed.ZERO[1:], p.buy),
            (p.sell[:-1], p.buy),
            (p.sell, (-1,) + p.buy[1:]),
            ((p.sell[0] + 1,) + p.sell[1:], feed.ZERO),
            (p.sell, (p.buy[0] + 1,) + p.buy[1:]),
            (feed.ZERO, p.buy),
        )
        with patch.object(feed, "following", side_effect=AssertionError("Рано открыт следующий сигнал")):
            for sold, bought in invalid:
                with self.subTest(sold=sold, bought=bought), self.assertRaises(ValueError):
                    advance(s, p, sold, bought)
            with self.assertRaises(ValueError):
                advance(s, replace(p, free=p.free + 1), p.sell, p.buy)
