"""Проверки денежного учета на вымышленных состояниях"""

import json
import unittest
from dataclasses import replace
from fractions import Fraction as Q

import run
from run import api, feed


class SettlementTests(unittest.TestCase):
    def setUp(self):
        row, self.plan = run.example()
        self.state = api.start(row, self.plan)
        self.half = self.state.receivable / 2

    def test_exact_terminal_cash_and_fee_at_both_prices(self):
        self.assertEqual(self.state.positions, (0, 1, 1))
        self.assertEqual(self.state.cash * 1000, Q("19.92"))
        self.assertEqual(self.state.receivable * 1000, Q("899.1"))
        self.assertEqual(self.state.commission * 1000, Q(".98"))

        for bp, cash, fee in ((0, "838.94", "1.06"), (10, "838.85992", "1.06008")):
            with self.subTest(bp=bp):
                close, status = api.resume(
                    self.state, received=2 * self.half, receipt_id="sale", quote_bp=bp
                )
                self.assertEqual(status, "COMPLETE")
                self.assertEqual(close.positions, (0, 2, 2))
                self.assertEqual(close.receivable, 0)
                self.assertEqual(close.cash * 1000, Q(cash))
                self.assertEqual(close.commission * 1000, Q(fee))
                self.assertEqual(close.nav * 1000, Q(cash) + 160)

    def test_half_receipt_waits_despite_cash_and_survives_reload(self):
        half_paid, status = api.resume(
            self.state, received=self.half, receipt_id="part", quote_bp=10
        )
        self.assertEqual(status, "WAIT_RECEIPT")
        self.assertEqual(half_paid.cash * 1000, Q("469.47"))
        self.assertGreater(half_paid.cash, self.plan["P2"] * (1 + feed.F) * (1 + feed.S))
        self.assertEqual(half_paid.positions, self.state.positions)
        self.assertEqual(half_paid.receivable, self.half)
        self.assertEqual(half_paid.nav, self.state.nav)
        saved = api.CashState.restore(json.loads(json.dumps(half_paid.snapshot())))
        self.assertEqual(saved, half_paid)
        self.assertEqual(api.resume(saved, quote_bp=10), (saved, "UNKNOWN_RECEIPT"))
        self.assertEqual(api.resume(saved, received=0, quote_bp=10), (saved, "WAIT_RECEIPT"))
        self.assertEqual(
            api.resume(saved, received=self.half, receipt_id="part", quote_bp=10),
            (saved, "WAIT_RECEIPT"),
        )
        for amount, key in ((self.half / 2, "part"), (self.half + Q(".00001"), "rest")):
            self.assertEqual(
                api.resume(saved, received=amount, receipt_id=key, quote_bp=10),
                (saved, "STOP_RECEIPT"),
            )
        close, status = api.resume(saved, received=self.half, receipt_id="rest", quote_bp=10)
        self.assertEqual(status, "COMPLETE")
        self.assertEqual(close.cash * 1000, Q("838.85992"))
        self.assertEqual(
            api.resume(close, received=self.half, receipt_id="rest", quote_bp=10),
            (close, "COMPLETE"),
        )

    def test_confirmed_credit_survives_rejected_price(self):
        credited, status = api.resume(
            self.state, received=2 * self.half, receipt_id="sale", quote_bp=11
        )
        self.assertEqual(status, "STOP_PRICE")
        self.assertEqual(credited.receivable, 0)
        self.assertEqual(credited.cash, self.state.cash + 2 * self.half)
        self.assertEqual(credited.positions, self.state.positions)
        self.assertEqual(credited.commission, self.state.commission)
        self.assertEqual(api.resume(credited), (credited, "UNKNOWN_PRICE"))
        self.assertEqual(api.resume(credited, quote_bp=10)[1], "COMPLETE")

    def test_exact_cash_touch_and_one_cent_short(self):
        due = self.plan["P2"] * (1 + feed.F) * (1 + feed.S)
        touch = replace(self.state, receivable=Q(0), cash=due)
        close, status = api.resume(touch, quote_bp=10)
        self.assertEqual((status, close.cash), ("COMPLETE", 0))
        short = replace(touch, cash=due - Q(1, 100_000))
        self.assertEqual(api.resume(short, quote_bp=10), (short, "STOP_CASH"))

    def test_contract_counts_and_empty_groups(self):
        expensive = feed.account((0,) * 7, (Q(".03"),) * 7, (Q(".095"),) * 7, Q(".96"))
        row, _ = run.example()

        def variant(r):
            return dict(r, plans=dict(STEP=feed.descend(r), WAIT=feed.descend(r, wait=True)))

        rows = [
            dict(book="H", status="FULL", variants=dict.fromkeys(feed.SIZES, variant(row))),
            dict(book="H", status="FULL", variants=dict.fromkeys(feed.SIZES, variant(expensive))),
            dict(book="B", status="STOP"),
        ]
        result, checks, coverage = api.audit(rows)
        self.assertEqual(api.settlement(iter(rows)), result)
        self.assertEqual(
            result["H"]["FULL"]["V"],
            dict(n=2, pending=2, both=1, half_short=1, full_short=0, wait_pending=2),
        )
        self.assertEqual(checks["H"]["FULL"]["V"]["wait_half_short"], 1)
        self.assertEqual(result["M"]["PARTIAL"]["100000"], dict.fromkeys(api.FIELDS, 0))
        self.assertEqual(coverage["B"]["STOP"], 1)


if __name__ == "__main__":
    unittest.main()
