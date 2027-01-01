from dataclasses import replace
from fractions import Fraction
from itertools import product
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r160 import feed
from r160.results.sol_4.api import release


def checks_at_shift(s, sold, bought, bp):
    """Независимый расчет на дробях по подтвержденным количествам"""
    shift = Fraction(bp, 10_000)
    fee = Fraction(1, 1000)
    debit = feed.value(s.price, bought) * (1 + shift) * (1 + fee)
    credit = feed.value(s.price, sold) * (1 - shift) * (1 - fee)
    q = tuple(old - a + b for old, a, b in zip(s.qty, sold, bought, strict=True))
    marks = tuple(p * a * feed.CENT for p, a in zip(s.price, q, strict=True))
    free = s.cash - debit
    nav = free + s.pending + s.rights + credit + sum(marks)
    return free >= 0, 5 * sum(marks) <= 4 * nav, 10 * max(marks) <= nav, nav > 0


class ReleaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cases = {s.name: s for s in feed.cases()}
        cls.start = cases["start"]
        cls.rotate = cases["rotate"]
        cls.order = feed.reference(cls.rotate)

    def test_exact_rotate_limit_covers_every_partial_buy(self):
        plan = self.order
        bp = release(self.rotate, plan, plan.sell)["max_bp"]
        self.assertEqual(bp, 165)
        all_buys = tuple(product(*(range(n + 1) for n in plan.buy)))
        self.assertEqual(len(all_buys), 36)
        self.assertTrue(all(
            all(checks_at_shift(self.rotate, plan.sell, buy, bp)) for buy in all_buys
        ))
        self.assertEqual(
            checks_at_shift(self.rotate, plan.sell, plan.buy, bp + 1),
            (True, True, False, True),
        )

    def test_release_wait_and_unknown(self):
        plan = self.order
        sold, _ = feed.fills(plan, "short_sale")
        for confirmation, status, buy in (
            (plan.sell, "RELEASE", plan.buy),
            (sold, "WAIT", feed.ZERO),
            (None, "UNKNOWN", feed.ZERO),
        ):
            with self.subTest(status=status):
                self.assertEqual(
                    release(self.rotate, plan, confirmation),
                    dict(status=status, buy=buy, max_bp=165),
                )

        target = (1,) + feed.ZERO[1:]
        start_order = feed.order(self.start, target)
        self.assertEqual(release(self.start, start_order, feed.ZERO)["status"], "RELEASE")
        self.assertEqual(release(self.start, start_order, None)["status"], "UNKNOWN")

    def test_cash_equality_and_pending_exclusion(self):
        target = (1,) + feed.ZERO[1:]
        mark = feed.value(self.start.price, target)
        cash = mark * 10_100 * 10_010 // 10_000**2
        s = replace(self.start, cash=cash, pending=6000 * feed.USD)
        order = feed.order(s, target)
        self.assertEqual(release(s, order, feed.ZERO)["max_bp"], 100)
        self.assertEqual(checks_at_shift(s, feed.ZERO, target, 100), (True,) * 4)
        self.assertEqual(checks_at_shift(s, feed.ZERO, target, 101), (False, True, True, True))

    def test_zero_nav_and_zero_trade_limits(self):
        liquidation = replace(self.start, qty=(1,) + feed.ZERO[1:], cash=0)
        plan = feed.order(liquidation, feed.ZERO)
        self.assertEqual(release(liquidation, plan, plan.sell)["max_bp"], 9_999)
        self.assertEqual(
            checks_at_shift(liquidation, plan.sell, feed.ZERO, 10_000),
            (True, True, True, False),
        )

        hold = feed.order(self.start, self.start.qty)
        self.assertEqual(release(self.start, hold, feed.ZERO)["max_bp"], 10_000)

    def test_rejects_bad_confirmations_and_stale_order(self):
        s, p = self.rotate, self.order
        excess = (p.sell[0] + 1, p.sell[1] - 1, *p.sell[2:])
        bad_vectors = (
            excess, (-1, *p.sell[1:]), (True, *p.sell[1:]),
            (1.0, *p.sell[1:]), p.sell[:-1], list(p.sell),
        )
        for sold in bad_vectors:
            with self.subTest(sold=sold), self.assertRaises(ValueError):
                release(s, p, sold)
        with self.assertRaises(ValueError):
            release(s, replace(p, credit=p.credit + 1), None)
        inadmissible = feed.order(s, (3, *feed.ZERO[1:]))
        self.assertFalse(inadmissible.ok)
        with self.assertRaises(ValueError):
            release(s, inadmissible, None)


if __name__ == "__main__":
    unittest.main()
