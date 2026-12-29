"""Граничные случаи общей подготовки, без торговых операций"""

import unittest
from fractions import Fraction as Q

from prepare import clearing, order, units
from rates import assessment, domain, extra, ticks


def book():
    row = dict(status="RECORDED", month=1, price_cents=1000, limit_cents=1100, filled=1)
    p = dict(year="2019", model="H", month=1, cash_micro=0, reserve_micro=0, prior_status="PASS")
    return [row], [p, dict(p, month=2, cash_micro=10003)]


class Cases(unittest.TestCase):
    def test_exact(self):
        self.assertEqual([ticks(1000, b) for b in (0, Q(1, 10**9), 10, 10 + Q(1, 10**9))], [0, 1, 1, 2])
        self.assertEqual(ticks(1001, 10), 2)
        with self.assertRaises(ValueError):
            units("3.456", 100)

    def test_side(self):
        self.assertEqual(extra(2, 1), 20006)
        self.assertEqual(extra(-2, 1), 19994)

    def test_cash(self):
        a, b = book()
        self.assertEqual(domain(a, b), ("BOUND", 10))
        self.assertEqual([i["slack_micro"] for i in assessment(a, b, 10)], [0, 0])
        b[-1]["cash_micro"] = 10002
        self.assertEqual(domain(a, b), ("BOUND", 0))
        b[-1]["prior_status"] = "UNKNOWN"
        self.assertEqual(domain(a, b), ("UNKNOWN", None))

    def test_price(self):
        a, b = book()
        a[0].update(filled=-1, limit_cents=998)
        b[-1]["cash_micro"] = 10**9
        self.assertEqual(domain(a, b), ("BOUND", 20))
        a[0]["limit_cents"] = 980
        self.assertEqual(domain(a, b), ("FULL", 200))

    def test_no_fill(self):
        z = dict(
            submitted_signed="12",
            limit_usd="50",
            side="BUY",
            execution="e",
            recorded="0",
            outcome="UNKNOWN",
            fill_record="ABSENT",
            filled_signed="",
            model_price_usd="",
            fee_usd="",
            nominal_usd="",
            security_id="X",
        )
        r = order(z, dict(execution="e", month=1))
        self.assertIsNone(r["price_cents"])
        self.assertIsNone(r["filled"])
        self.assertEqual(list(assessment([r], book()[1], 100))[0]["buy_extra_micro"], 0)
        with self.assertRaises(ValueError):
            order(dict(z, filled_signed="0"), dict(execution="e"))

    def test_release(self):
        days = [dict(date=d, sales_micro=n) for d, n in zip("abcd", (10, 10, 0, 0))]
        self.assertEqual(clearing(days, 10, "d"), ("CLEARED", "c"))
        self.assertEqual(clearing(days, 10, "c")[0], "UNKNOWN")
        days[1]["sales_micro"] = 8
        self.assertEqual(clearing(days, 10, "d")[0], "UNKNOWN")

    def test_tied_jump(self):
        a, b = book()
        a.append(dict(a[0], filled=-1, limit_cents=900))
        b[-1]["cash_micro"] = 19999
        self.assertEqual(domain(a, b), ("BOUND", 0))
        b[-1]["cash_micro"] = 20000
        self.assertEqual(domain(a, b), ("BOUND", 10))
