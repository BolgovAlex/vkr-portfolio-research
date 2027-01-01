"""Авторские проверки допуска заявки и окончательного ответа R184"""

from copy import deepcopy
from fractions import Fraction
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r184 import feed
from r184.results.sol_4.api import fill, orders, study


class TestExecution(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = feed.snapshot(feed.initial())
        cls.ex = feed.example()
        cls.study = study()

    def test_orders_use_only_signal_and_match_reference(self):
        before = deepcopy(self.ctx)
        target = self.ex["target"].copy()
        with patch.object(feed, "read", side_effect=AssertionError), patch.object(
            feed, "closing", side_effect=AssertionError,
        ):
            ticket = orders(self.ctx, target)
        self.assertEqual(ticket, self.ex["ticket"])
        self.assertEqual(self.ctx, before)
        self.assertEqual(target, self.ex["target"])

    def test_cash_only_limit_and_empty_plan(self):
        ctx = dict(
            self.ctx, cash=10_000_000, old={"TEST_B": 1},
            marks={"TEST_A": 1000, "TEST_B": 10000, "TEST_C": 300},
        )
        self.assertEqual(
            orders(ctx, {"TEST_A": 1, "TEST_C": 4}),
            dict(sells={"TEST_B": [-1, 9990]}, buys={"TEST_C": [3, 300]}, reserve=9_002_700),
        )
        self.assertEqual(orders(ctx, ctx["old"]), dict(sells={}, buys={}, reserve=0))
        self.assertEqual(fill({}, {}), {})
        with self.assertRaisesRegex(ValueError, "^STOP"):
            orders(dict(ctx, marks=dict(ctx["marks"], TEST_C=True)), {"TEST_C": 1})
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            orders(ctx, {"TEST_D": 1})

    def test_at_limit_partial_and_refused_are_exact(self):
        side = {"TEST_C": [33, 300], "TEST_D": [1, 400]}
        reports = {"TEST_D": [0, None], "TEST_C": [17, 300]}
        saved = deepcopy((side, reports))
        result = fill(side, reports)
        self.assertEqual(list(result), ["TEST_C", "TEST_D"])
        self.assertEqual(result["TEST_C"], self.ex["buys"]["TEST_C"])
        self.assertEqual(result["TEST_D"], dict(qty=0, price=None, fee=0, net=0))
        self.assertEqual((side, reports), saved)
        self.assertEqual(fill(self.ex["ticket"]["sells"], self.ex["sale_reports"]), self.ex["sales"])

    def test_invalid_confirmation_and_missing_report_are_distinct(self):
        side = {"TEST_C": [33, 300]}
        for answer in ([17, 301], [34, 300], [-1, 300], [True, 300], [0, 300], [1, True]):
            with self.subTest(answer=answer), self.assertRaisesRegex(ValueError, "^STOP"):
                fill(side, {"TEST_C": answer})
        for report in ({}, {"TEST_C": [17, None]}, {"TEST_C": None}):
            with self.subTest(report=report), self.assertRaisesRegex(ValueError, "^UNKNOWN"):
                fill(side, report)
        with self.assertRaisesRegex(ValueError, "^STOP"):
            fill({"TEST_A": [-2, 999]}, {"TEST_A": [-1, 998]})
        with self.assertRaisesRegex(ValueError, "^STOP"):
            fill(side, {"TEST_C": [0, None], "TEST_D": [0, None]})

    def test_packet_costs_and_rounding(self):
        result = self.study
        stats = result["execution"]
        self.assertEqual(stats["sells"]["slippage_bp"], "10")
        self.assertEqual(stats["buys"]["slippage_usd"], "0.000000")
        self.assertEqual(Fraction(stats["all"]["slippage_bp"]), Fraction(400, 57))
        self.assertEqual(stats["all"]["fee_usd"], "0.051264")
        self.assertEqual(stats["all"]["fee_bp_on_execution"], "3")
        self.assertEqual(Fraction(stats["buys"]["fill_pct"]), Fraction(1700, 33))
        self.assertEqual(result["rounding"]["marks"], 12)
        self.assertEqual(len(result["rounding"]["below_10_bp"]), 10)
        self.assertEqual(result["rounding"]["zero_band"], ["TEST_C", "TEST_H", "TEST_I"])
        self.assertEqual(result["rounding"]["rows"]["TEST_C"]["one_cent_buy_distance_bp"], "100/3")
        self.assertEqual(result["unspent_buy_reserve_micro"], 48_014_400)

    def test_refusal_has_no_relative_slippage(self):
        rejected = self.study["buy_confirmation_cases"]["reject"]
        self.assertEqual(rejected["fill_pct"], "0")
        self.assertIsNone(rejected["slippage_bp"])
        self.assertIsNone(rejected["fee_bp_on_execution"])


if __name__ == "__main__":
    unittest.main()
