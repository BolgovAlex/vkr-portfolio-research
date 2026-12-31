from fractions import Fraction as F
import unittest

from api import feed, structure
from bounds import loss_by_limit
from publication import disclose
from run import on_signal


class StructureTest(unittest.TestCase):
    def test_sales_cannot_finance_purchase(self):
        c, e, w = (0.08, 0), 0.9, (0.08, 0.08)
        p = feed.plans(c, e, w)
        s = dict(c=c, e=e, plans=dict.fromkeys(feed.RULES, p), targets=dict.fromkeys(feed.RULES, w))
        r = structure(s, "robust", "simple")
        self.assertEqual(set(r), {"kept", "bought", "forced", "voluntary", "turnover",
                                  "fee", "shift", "free"})
        self.assertAlmostEqual(r["free"], 0)
        self.assertAlmostEqual(r["kept"], 0.08)
        self.assertAlmostEqual(r["bought"], 0.02 / (1 + feed.BUY))
        self.assertEqual(r["forced"], e)
        self.assertEqual(r["voluntary"], 0)
        self.assertAlmostEqual(r["turnover"], 0.98 + p["simple"]["F"] - 2 * r["kept"])
        self.assertAlmostEqual(r["fee"], feed.FEE * (1.001 * r["bought"] + 0.999 * e))
        self.assertAlmostEqual(r["shift"], feed.SHIFT * r["turnover"])
        values, active = on_signal(s)
        self.assertEqual(active["robust"], ("cash",))
        self.assertGreater(values["robust", "reserve", "unused"], 0)
        self.assertEqual(values["robust", "reserve", "cash"], 0)
        self.assertAlmostEqual(values["robust", "retain", "simple", "stock"], 0)

    def test_tied_caps_count_once(self):
        pieces, active, lower, upper = loss_by_limit(F(9, 10), 1, (0,) * 8, (F(1, 5),) * 8, 1)
        self.assertEqual(active, ("stock_cap", "individual_caps"))
        self.assertEqual(pieces["joint"], F(2, 25))
        self.assertEqual(sum(pieces.values()), upper - lower)

    def test_switch_from_stock_cap_to_cash_with_nonzero_slope(self):
        pieces, _, _, _ = loss_by_limit(
            F(1, 2), 1, (F(1, 5),) + (0,) * 9, (F(1, 5),) * 10, F(21, 50),
        )
        self.assertEqual(pieces["stock_cap"], F(2, 25))
        self.assertEqual(pieces["cash"], F(1, 25))
        self.assertEqual(pieces["individual_caps"], 0)
        self.assertEqual(pieces["joint"], 0)


class PublicationTest(unittest.TestCase):
    def test_known_complement_and_cross_table_difference(self):
        ready = [True] * 10 + [False] * 5
        private = tuple(i / 100 if i <= 4 else 0 for i in range(1, 16))
        published = tuple(i / 100 for i in range(1, 16))
        nearby = tuple(a + b for a, b in zip(published, private))
        fixed = tuple(float(r) - delta for r, delta in zip(ready, private))
        allowed = disclose(
            dict(baseline=published, nearby=nearby, fixed=fixed, zero=(0,) * 15),
            ready, feed.TOL,
        )
        self.assertAlmostEqual(allowed["baseline"], 0.08)
        self.assertIsNone(allowed["fixed"])
        self.assertIsNone(allowed["nearby"])
        self.assertEqual(allowed["zero"], 0)

    def test_difference_of_sum_and_two_released_means(self):
        one = (0.1, 0.2) * 6
        two = (0.2, 0.1, 0.0) * 4
        rare_loss = (0.01, 0.02) + (0,) * 10
        total = tuple(a + b + c for a, b, c in zip(one, two, rare_loss))
        allowed = disclose(dict(one=one, two=two, total=total), [True] * 12,
                           feed.TOL, related=(rare_loss,))
        self.assertIsNotNone(allowed["one"])
        self.assertIsNotNone(allowed["two"])
        self.assertIsNone(allowed["total"])
