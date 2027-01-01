"""Вымышленные проверки точного допуска R167"""

import unittest
from fractions import Fraction as Q

from run import feed
from api import required, settlement, signal_thresholds


def synthetic(saved):
    a = feed.book(1000, (0, Q(".98"), 0), (Q(".09"), 0, 0), 0)
    b = feed.book(1000, (Q(".04"), 0, Q(".93")), (0, 0, 0), 0)
    books = dict(H=a, B=b, M=b)
    pairs = {
        name: feed.merge(*(books[book] for book in name), saved=saved if name == "HB" else 0)
        for name in feed.PAIRS
    }
    return dict(books=books, pairs=pairs)


class SettlementTests(unittest.TestCase):
    def test_zero_sales_and_touch(self):
        bill = 1 + feed.F
        self.assertEqual(required(1, 0, bill - feed.EPS), 0)
        self.assertIsNone(required(1, 0, bill - 2 * feed.EPS))
        cash = bill - feed.EPS - (1 - feed.F) / 4
        self.assertEqual(required(1, 1, cash), Q(1, 4))
        self.assertEqual(feed.need(1, 1, cash, Q(1, 4)), feed.EPS)
        self.assertGreater(feed.need(1, 1, cash, Q(1, 4) - feed.EPS), feed.EPS)
        self.assertGreater(required(1, 1, feed.ZERO), 1)

    def test_separate_uses_unscaled_books(self):
        bill = 1 + feed.F
        a = dict(P=1, S=0, C=bill - Q(3, 2) * feed.EPS)
        b = dict(P=0, S=0, C=0)
        pair = dict(P=Q(1, 2), S=0, C=a["C"] / 2, K=0, gross_p=Q(1, 2), gross_s=0)
        wanted = dict(SEPARATE=None, POOL=0, LOCK=0, NET=0)
        self.assertEqual(signal_thresholds(a, b, pair), wanted)
        gaps = feed.gaps(a, b, dict(pair, X=0), 0)
        self.assertGreater(gaps["SEPARATE"], feed.EPS)
        self.assertLessEqual(gaps["POOL"], feed.EPS)

    def test_current_saving_cannot_fund_its_own_payment_twice(self):
        row = synthetic(saved=0)
        a, b = row["books"]["H"], row["books"]["B"]
        p = row["pairs"]["HB"]
        self.assertEqual((p["P"], p["C"], p["saving"]), (25, 25, Q(".012")))
        gap = feed.gaps(a, b, p, 0)["NET"]
        self.assertEqual(gap, Q(".0075"))
        self.assertGreater(gap, feed.EPS)
        self.assertLess(gap - p["saving"], feed.EPS)

        group = settlement([row])["HB"]
        self.assertEqual(group["n"], 1)
        self.assertEqual(group["crossed"], 1)
        self.assertEqual(group["grid"]["0"], dict(pool_ok=0, net_ok=0))
        self.assertEqual(group["first_grid"], dict.fromkeys(feed.MODES, 25))
        self.assertTrue(group["lowers_now"])
        self.assertFalse(group["lowers_past"])

    def test_joint_threshold_can_stay_put_despite_local_gain(self):
        unsaved = synthetic(saved=0)
        saved = synthetic(saved=Q(".01"))
        local = settlement([saved])["HB"]
        self.assertEqual(local["grid"]["0"], dict(pool_ok=0, net_ok=1))
        self.assertEqual(local["first_grid"]["NET"], 0)
        self.assertTrue(local["lowers_past"])
        joint = settlement(iter([unsaved, saved]))["HB"]
        self.assertEqual(joint["first_grid"]["NET"], 25)
        self.assertFalse(joint["lowers_past"])
        self.assertEqual(joint["grid"]["25"], dict(pool_ok=2, net_ok=2))

    def test_missing_support_does_not_make_grid_pass(self):
        result = settlement([])
        self.assertEqual(result["HB"]["first_grid"], dict.fromkeys(feed.MODES))
        self.assertEqual(result["HB"]["n"], 0)
        self.assertFalse(result["HB"]["lowers_now"])


if __name__ == "__main__":
    unittest.main()
