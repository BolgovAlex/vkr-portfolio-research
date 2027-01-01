import sys
import unittest
from copy import deepcopy
from fractions import Fraction
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from api import bridge, describe
from r198 import feed


A, B = "TEST_A", "TEST_B"
USD = feed.USD


def execution(quantity, price):
    fee = 3 * abs(quantity) * price
    return {"qty": quantity, "price": price, "fee": fee, "net": -quantity * price * feed.CENT - fee}


def example(cash, old, marks, close, sales=None, buys=None, claims=None, credits=None, dividends=None):
    claims = {} if claims is None else claims
    return {
        "step": 80,
        "cash": cash,
        "old": old,
        "claims": claims,
        "marks": marks,
        "nav": cash + sum(claims.values()) + sum(q * marks[k] * feed.CENT for k, q in old.items()),
        "active": sorted(marks),
        "next": {"step": 81, "active": sorted(close), "marks": close},
        "credits": {} if credits is None else credits,
        "dividends": dict.fromkeys(old, 0) if dividends is None else dividends,
        "sales": {} if sales is None else sales,
        "buys": {} if buys is None else buys,
    }


class BridgeTests(unittest.TestCase):
    def test_exact_stages_with_credits_claims_and_both_sides(self):
        state = example(
            20 * USD, {A: 4, B: 1}, {A: 1000, B: 800}, {A: 1100, B: 950},
            sales={A: execution(-2, 990)}, buys={B: execution(2, 805)},
            claims={"79/S/TEST_A": 5 * USD, "79/D/TEST_B": 7 * USD},
            credits={"79/S/TEST_A": True, "79/D/TEST_B": False},
            dividends={A: 250_000, B: 100_000},
        )
        before = deepcopy(state)
        r = bridge(state)
        self.assertEqual(state, before)
        self.assertEqual(r["nav"], {"HOLD": 86_600_000, "SALES": 84_394_060, "DONE": 87_289_230})
        self.assertEqual(r["by_name"], {A: -2_205_940, B: 2_895_170})
        self.assertEqual((r["sales_delta"], r["buys_delta"], r["net"]), (-2_205_940, 2_895_170, 689_230))
        self.assertEqual((r["hold_delta"], r["account_delta"]), (6_600_000, 7_289_230))
        self.assertEqual((r["gross"], r["slippage"], r["fee"], r["residual"]), (1_000_000, 300_000, 10_770, 0))
        self.assertEqual(r["stages"]["SALES"]["cash"], r["stages"]["HOLD"]["cash"])
        self.assertEqual(r["stages"]["DONE"]["cash"], 8_895_170)
        self.assertEqual(r["stages"]["DONE"]["claims"], 27_894_060)
        self.assertEqual(r["offset"]["fraction"], str(Fraction(4_411_880, 5_101_110)))

    def test_exact_cancellation_differs_from_empty_and_single_side(self):
        s = example(60 * USD, {A: 1}, {A: 5000, B: 5000}, {A: 5002, B: 5005},
                    sales={A: execution(-1, 5000)}, buys={B: execution(1, 5000)})
        r = bridge(s)
        self.assertEqual((r["net"], r["by_name"], r["offset"]["fraction"]), (0, {A: -35000, B: 35000}, "1"))
        self.assertIn("погасили 100,00%", describe(r))
        sale = bridge({**s, "buys": {}})
        self.assertEqual((sale["sides"], sale["offset"]["fraction"], sale["buys_delta"]), ("SALES_ONLY", "0", 0))
        empty = bridge({**s, "sales": {}, "buys": {}})
        self.assertEqual(empty["sides"], "NONE")
        self.assertEqual(empty["offset"]["reason"], "NO_TRADES")
        self.assertIsNone(empty["offset"]["fraction"])

    def test_zero_contribution_with_confirmed_purchase(self):
        s = example(150 * USD, {}, {B: 10000}, {B: 10003}, buys={B: execution(1, 10000)})
        r = bridge(s)
        self.assertEqual((r["sides"], r["by_name"], r["net"]), ("BUYS_ONLY", {B: 0}, 0))
        self.assertEqual(r["offset"]["reason"], "ALL_ZERO")
        self.assertIsNone(r["offset"]["fraction"])
        self.assertIn("Вклад по каждому исполненному выпуску равен нулю", describe(r))

    def test_end_of_step_credit_does_not_fund_purchase(self):
        s = example(USD, {}, {B: 500}, {B: 500}, buys={B: execution(1, 500)},
                    claims={"79/S/TEST_B": 100 * USD}, credits={"79/S/TEST_B": True})
        with self.assertRaisesRegex(ValueError, "^STOP$"):
            bridge(s)

    def test_missing_right_and_wrong_fee_are_distinguished(self):
        s = example(10 * USD, {A: 1}, {A: 1000}, {A: 1000}, sales={A: execution(-1, 1000)})
        missing = bridge({**s, "dividends": {}})
        self.assertEqual(missing["status"], "UNKNOWN")
        self.assertIsNone(missing["net"])
        self.assertIn("Не хватает", describe(missing))
        wrong = {**s, "sales": {A: {**s["sales"][A], "fee": 0}}}
        with self.assertRaisesRegex(ValueError, "^STOP$"):
            bridge(wrong)


if __name__ == "__main__":
    unittest.main()
