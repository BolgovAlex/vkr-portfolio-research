"""Денежные проверки R169 на вымышленных состояниях"""

import unittest
from fractions import Fraction as Q

from run import feed
from api import cash_components, funding


def book_with_steps(x, c, e):
    """На половине масштаба выбранный риск точно упирается в бюджет"""
    book = dict(x=x, c=c, e=e)
    half = feed.trade(book, 5000)
    return dict(
        book,
        k=dict(MAX=10000, MIX=10000, ROBUST=5000),
        risk=dict(MAX=Q(".04"), MIX=Q(".04"), ROBUST=2 * (feed.BUDGET - half["fee"])),
    )


class FundingTests(unittest.TestCase):
    def setUp(self):
        self.book = book_with_steps((Q(".08"), 0), (0, Q(".89")), Q(".05"))

    def test_exact_balance_keeps_sales_and_exit_separate(self):
        half = cash_components(self.book, feed.trade(self.book, 5000))
        self.assertEqual(half.opening, Q(".06"))
        self.assertEqual(half.buys, Q(".04"))
        self.assertEqual(half.buy_debit, Q(".040012"))
        self.assertEqual(half.matched_sales, Q(".89"))
        self.assertEqual(half.exits, Q(".05"))
        self.assertEqual(half.matched_credit, Q(".889733"))
        self.assertEqual(half.exit_credit, Q(".049985"))
        self.assertEqual(half.before_receipt, Q(".019988"))
        self.assertEqual(half.fee, Q(".000294"))
        self.assertEqual(half.after_receipt, Q(".959706"))
        full = cash_components(self.book, feed.trade(self.book, 10000))
        self.assertEqual(full.before_receipt, Q("-.020024"))
        self.assertEqual(full.after_receipt, Q(".919694"))

    def test_exact_touch_before_receipt_and_tiny_shortage(self):
        book = dict(x=(Q(".08"), 0), c=(0, Q(".819976")), e=Q(".1"))
        equal = cash_components(book, feed.trade(book, 10000))
        self.assertEqual(equal.before_receipt, 0)
        epsilon = Q(1, 10**12)
        book["c"] = (0, Q(".819976") + epsilon)
        short = cash_components(book, feed.trade(book, 10000))
        self.assertEqual(short.before_receipt, -epsilon)
        self.assertGreater(short.after_receipt, 0)

    def test_fee_can_increase_on_a_smaller_admissible_package(self):
        book = dict(x=(Q(".08"),), c=(Q(".07"),), e=Q(".05"))
        plans = [feed.trade(book, k) for k in (10000, 8750, 5000)]
        self.assertTrue(all(feed.fits(plan, Q(".04")) for plan in plans))
        large, touch, small = (cash_components(book, plan) for plan in plans)
        self.assertEqual((large.fee, touch.fee, small.fee),
                         (Q(".000018"), Q(".000015"), Q(".000024")))
        self.assertLess(large.after_receipt, touch.after_receipt)
        self.assertLess(touch.after_receipt, small.after_receipt)
        self.assertEqual(small.after_receipt - large.after_receipt, Q(".04") - (small.fee - large.fee))

    def test_counts_are_on_selected_packages_including_zero_buy(self):
        sell_more = book_with_steps((Q(".08"),), (Q(".07"),), Q(".05"))
        rows = [
            dict(ready=True, books=dict.fromkeys(feed.BOOKS, self.book)),
            dict(ready=True, books=dict.fromkeys(feed.BOOKS, sell_more)),
            dict(ready=False, books={}),
        ]
        result = funding(iter(rows))
        expected = dict(
            active=2, gap=2, cut=2, mix_cut=2, prefunded=dict(MAX=1, ROBUST=2),
            newly_funded=1, lost_funding=0, higher_fee=1, lower_cash=0,
        )
        self.assertEqual(result, dict.fromkeys(feed.BOOKS, expected))

    def test_full_funding_does_not_override_risk_admission(self):
        invalid = dict(self.book, risk=dict(self.book["risk"], ROBUST=Q(".5")))
        row = dict(ready=True, books=dict.fromkeys(feed.BOOKS, invalid))
        with self.assertRaisesRegex(ValueError, "STOP_ADMISSION"):
            funding([row])


if __name__ == "__main__":
    unittest.main()
