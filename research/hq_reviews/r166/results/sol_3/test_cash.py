"""Проверки на искусственных состояниях с замороженными позициями"""

import unittest
from fractions import Fraction as Q
from itertools import product

import run
from run import api, feed


class CashTests(unittest.TestCase):
    def setUp(self):
        self.row, self.plan = run.example()
        self.caps = tuple(c for c, _ in self.row["frozen"])
        self.u = (Q(".04"), Q(".03"))

    def start(self, u):
        return api.start(self.row, self.plan, mode="LIMIT", bp=100, nominals=u)

    def test_rounding_cash_and_confirmed_receipt_are_distinct(self):
        start = self.start(self.u)
        total = start.receivable
        self.assertEqual(start.positions, (0, 1, 1))
        self.assertEqual(start.cash * 1000, Q("49.92"))
        self.assertEqual(total * 1000, Q("799.2"))
        self.assertEqual(start.commission * 1000, Q(".88"))
        self.assertEqual(start.nav() * 1000, Q("999.12"))

        half, status = api.resume(start, received=total / 2, receipt_id="part", quote_bp=10)
        self.assertEqual(status, "WAIT_RECEIPT")
        self.assertEqual(half.cash * 1000, Q("449.52"))
        self.assertEqual(half.receivable, total / 2)
        self.assertGreater(half.cash, api.cash_bounds(self.row, self.plan, 100).debit2)
        self.assertEqual(half.nav(), start.nav())
        self.assertEqual(api.resume(half, quote_bp=10), (half, "UNKNOWN_RECEIPT"))
        self.assertEqual(api.resume(half, received=0, quote_bp=10), (half, "WAIT_RECEIPT"))
        self.assertEqual(
            api.resume(half, received=total / 2, receipt_id="part", quote_bp=10),
            (half, "WAIT_RECEIPT"),
        )
        self.assertEqual(
            api.resume(half, received=total / 4, receipt_id="part", quote_bp=10),
            (half, "STOP_RECEIPT"),
        )

        final, status = api.resume(half, received=total / 2, receipt_id="rest", quote_bp=10)
        self.assertEqual(status, "COMPLETE")
        self.assertEqual((final.positions, final.receivable), ((0, 2, 2), 0))
        self.assertEqual(final.cash * 1000, Q("768.95992"))
        self.assertEqual(final.commission * 1000, Q(".96008"))
        self.assertEqual(final.nav((Q(".01"), Q("-.01"))) * 1000, Q("999.05992"))
        self.assertEqual(
            api.resume(final, received=total / 2, receipt_id="rest", quote_bp=10),
            (final, "COMPLETE"),
        )

    def test_exact_bounds_and_joint_minima(self):
        for bp in (0, 100):
            for quote in (0, 10):
                with self.subTest(bp=bp, quote=quote):
                    bounds = api.cash_bounds(self.row, self.plan, bp, quote_bp=quote)
                    corners = []
                    h = Q(bp, 10_000)
                    for u in product(*[(0, c) for c in self.caps]):
                        opened = self.start(u)
                        close, status = api.resume(
                            opened, received=opened.receivable, receipt_id="all", quote_bp=quote
                        )
                        self.assertEqual(status, "COMPLETE")
                        for r in product((-h, h), repeat=len(u)):
                            corners.append((close.cash, close.nav(r)))
                    cash, capital = zip(*corners, strict=True)
                    self.assertEqual((min(cash), max(cash)), bounds.after_second)
                    self.assertEqual((min(capital), max(capital)), bounds.capital)
                    self.assertIn((min(cash), min(capital)), corners)
                    self.assertEqual(min(c / b for c, b in corners), min(cash) / max(capital))
                    if bp:
                        self.assertGreater(min(cash) / min(capital), min(cash) / max(capital))

    def test_price_stop_keeps_credited_cash(self):
        opened = self.start(self.u)
        credited, status = api.resume(
            opened, received=opened.receivable, receipt_id="all", quote_bp=11
        )
        self.assertEqual(status, "STOP_PRICE")
        self.assertEqual(credited.cash, opened.cash + opened.receivable)
        self.assertEqual(credited.positions, opened.positions)
        self.assertEqual(credited.commission, opened.commission)
        self.assertEqual(api.resume(credited), (credited, "UNKNOWN_PRICE"))
        self.assertEqual(api.resume(credited, quote_bp=10)[1], "COMPLETE")

    def test_twenty_percent_touch(self):
        row = feed.account((), (), (), 0, ((Q(".1"), Q(".1")),) * 8)
        plan = feed.package(row)
        touch = api.cash_bounds(row, plan, 0)
        stressed = api.cash_bounds(row, plan, 10)
        self.assertEqual(touch.after_second[0] / touch.capital[1], Q("0.2"))
        self.assertFalse(feed.failures(row, plan, "LIMIT", 0))
        self.assertLess(stressed.after_second[0] / stressed.capital[1], Q("0.2"))
        self.assertIn("stocks", feed.failures(row, plan, "LIMIT", 10))

    def test_fixed_package_and_contract_counts(self):
        expensive = feed.account(
            (0,) * 7, (Q(".03"),) * 7, (Q(".095"),) * 7, Q(".93"), ((Q(".03"), Q(".05")),)
        )
        rows = [
            dict(self.row, book="H", plans={100: self.plan}),
            dict(expensive, book="H", plans={100: feed.package(expensive)}),
        ]
        result, checks = api.audit(rows)
        self.assertEqual(api.cash(iter(rows)), result)
        self.assertEqual(
            result["H"]["LIMIT"]["100"],
            dict(n=2, passed=2, actions=2, buys=2, pending=2, half_short=1, full_short=0),
        )
        self.assertEqual(
            result["H"]["TARGET"]["100"],
            dict(n=2, passed=1, actions=1, buys=1, pending=1, half_short=1, full_short=0),
        )
        self.assertEqual(checks["H"]["LIMIT"]["100"], dict(cash20=2, cash20_touch=0))
        self.assertEqual(result["M"]["LIMIT"]["1000"], dict.fromkeys(api.FIELDS, 0))
        with self.assertRaisesRegex(ValueError, "STOP_PLAN"):
            api.start(self.row, self.plan, mode="TARGET", bp=100, nominals=self.u)


if __name__ == "__main__":
    unittest.main()
