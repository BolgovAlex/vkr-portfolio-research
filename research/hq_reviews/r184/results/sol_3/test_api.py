"""Авторские проверки платежа, начисления и повторного погашения"""

from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r184 import feed
from r184.results.sol_3.api import events, study


class EventsTests(unittest.TestCase):
    def setUp(self):
        self.ctx = feed.snapshot(feed.initial())
        self.ex = feed.example()
        self.end = feed.closing()

    def test_manual_payments_and_timing(self):
        args = (self.ctx, self.ex["sales"], self.end["credits"], self.end["dividends"])
        saved = deepcopy(args)
        with patch.object(feed, "read", side_effect=AssertionError):
            payments = events(*args)
        self.assertEqual(args, saved)
        self.assertEqual(payments, self.ex["payments"])
        self.assertEqual(payments["earned"], 275_000)
        self.assertEqual(payments["sales_net"], 119_844_036)
        self.assertEqual(payments["credited"], 20_000_000)
        self.assertNotIn("72/D/TEST_B", payments["claims"])

        r = study()
        self.assertEqual(r["accrual_error"], -50_000)
        self.assertEqual(r["shares_effect_at_next_signal"], 7)
        self.assertEqual(r["timelines"]["0"][0]["cash"], 738_984_700)
        self.assertEqual(r["timelines"]["1"][0]["cash"], 718_984_700)
        for delay, expected in (("0", [242, 242, 242, 242]), ("1", [235, 242, 242, 242]),
                                ("3", [235, 235, 235, 242])):
            rows = r["timelines"][delay]
            self.assertEqual([p["buyable_c"] for p in rows], expected)
            self.assertEqual([p["nav"] for p in rows], [1_001_853_736] * 4)
            self.assertTrue(all(p["claims"]["72/S/TEST_B"] == 99_870_030 for p in rows))

    def test_false_credit_and_zero_rates_differ_from_missing_values(self):
        old_key = next(iter(self.ctx["claims"]))
        no_credit = {old_key: False}
        rates = dict.fromkeys(self.ctx["old"], 0)
        rejected = {"TEST_A": dict(qty=0, price=None, fee=0, net=0)}
        r = events(self.ctx, rejected, no_credit, rates)
        self.assertEqual(r, dict(claims=self.ctx["claims"], credited=0, earned=0, sales_net=0))
        for credits, dividends in (({}, rates), ({old_key: None}, rates),
                                   (no_credit, {"TEST_A": 0}), (no_credit, dict(rates, TEST_B=None))):
            with self.subTest(credits=credits, dividends=dividends), self.assertRaisesRegex(ValueError, "^UNKNOWN"):
                events(self.ctx, rejected, credits, dividends)
        with self.assertRaisesRegex(ValueError, "^STOP"):
            events(self.ctx, rejected, {old_key: 0}, rates)
        with self.assertRaisesRegex(ValueError, "^STOP"):
            events(self.ctx, rejected, no_credit, dict(rates, TEST_B=False))

    def test_repeat_and_same_step_sales_credit_are_rejected(self):
        old_key = next(iter(self.ctx["claims"]))
        rates = self.end["dividends"]
        credits = self.end["credits"]
        sales = self.ex["sales"]
        with self.assertRaisesRegex(ValueError, "^STOP"):
            events(self.ctx, sales, {**credits, "72/S/TEST_A": True}, rates)
        paid = events(self.ctx, sales, credits, rates)
        cash = self.ctx["cash"] + paid["credited"] + sum(r["net"] for r in self.ex["buys"].values())
        step, old, claims, marks = 73, {"TEST_A": 9, "TEST_C": 17}, paid["claims"], self.end["next"]["marks"]
        next_ctx = dict(
            step=step, cash=cash, old=old, claims=claims, marks=marks,
            nav=feed.check_state(step, cash, old, claims, marks),
        )
        with self.assertRaisesRegex(ValueError, "^STOP"):
            events(next_ctx, {}, {old_key: True}, dict.fromkeys(old, 0))

    def test_empty_cash_only_account_and_bad_sale(self):
        ctx = dict(step=72, cash=10, old={}, claims={}, marks={}, nav=10)
        self.assertEqual(events(ctx, {}, {}, {}), dict(claims={}, credited=0, earned=0, sales_net=0))
        sales = {"TEST_A": dict(self.ex["sales"]["TEST_A"], net=1)}
        with self.assertRaisesRegex(ValueError, "^STOP"):
            events(self.ctx, sales, self.end["credits"], self.end["dividends"])


if __name__ == "__main__":
    unittest.main()
