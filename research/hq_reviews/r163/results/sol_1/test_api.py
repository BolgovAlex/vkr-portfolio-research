from math import log, log1p
import unittest

from api import _Range, _owner_difference, _paid_log, _status, _study, feed, growth


def entry(v, g, base_need, hot_need, a=0.99):
    cash = 0.1
    weight = 0.7
    points = {}
    for fee in feed.FEES:
        for price, scale, d in ((feed.BASE, 1.0, base_need), (feed.HOT, a, hot_need)):
            points[fee, price] = {
                "A": scale,
                "payment": cash + d,
                "proceeds": d + scale * (1 - weight),
                "z": log(scale),
            }
    return dict(base=dict.fromkeys(feed.FEES, v), cash=cash, weight=weight, points=points, G=g)


class GrowthTests(unittest.TestCase):
    def test_base_can_pay_without_guarantee_on_common_calendars(self):
        rows = (
            {"books": {"H": entry(1, 2, 0.05, 0.07), "M": entry(1, 1.9, 0.05, 0.07)}},
            {"books": {"H": entry(2, 1.1, 0.3, 0.55, 0.98), "M": entry(1.9, 1.0, 0.1, 0.12)}},
        )
        result, paths = _study(rows, paths=True)
        self.assertEqual(result, growth(rows))
        half = feed.GRID.index(50)
        self.assertFalse(result["10"]["HM"]["0"]["sym"][half])
        self.assertEqual(result["10"]["HM"]["0"]["hurdle"][half], "STOP")
        self.assertTrue(paths["10"]["HM"]["0"]["base"]["funded"][half])
        self.assertFalse(paths["10"]["HM"]["0"]["low"]["funded"][half])

    def test_payment_edge_and_stop_before_looking_at_outcome(self):
        self.assertTrue(feed.funded(1.0, 50))
        self.assertFalse(feed.funded(1.0 + 4 * feed.EPS, 50))
        e = entry(1, 1, 0.05, 0.07)
        del e["G"]
        rows = ({"books": {"H": e}},)
        self.assertIsNone(_paid_log(rows, "H", 10, (), 0, 100))

    def test_owner_ratio_can_change_calendar_order(self):
        first, second = log(1.10), log(1.12)
        a = _owner_difference(50, first, log(2))
        b = _owner_difference(50, second, log(0.5))
        self.assertLess(first, second)
        self.assertGreater(a, b)
        self.assertAlmostEqual(a, log(1.6 / 1.5))
        self.assertAlmostEqual(b, log(0.78 / 0.75))
        lo, hi = _Range(first, second, log(0.5), log(2)).owner(50)
        self.assertLessEqual(lo, min(a, b))
        self.assertGreaterEqual(hi, max(a, b))

    def test_negative_edge_uses_the_larger_m_and_threshold_is_inclusive(self):
        d = log(0.9)
        interval = _Range(d, d, log(0.5), log(2))
        lo, hi = interval.owner(50)
        self.assertAlmostEqual(lo, log(2.8 / 3))
        self.assertAlmostEqual(hi, log(1.45 / 1.5))
        self.assertEqual(interval.owner(0), (0, 0))
        self.assertEqual(interval.owner(100), (d, d))
        threshold = log1p(0.005)
        self.assertEqual(_status((threshold, threshold), threshold), "AT_LEAST")
        self.assertEqual(_status((0, threshold), threshold), "UNRESOLVED")
        self.assertEqual(_status((0, threshold / 2), threshold), "BELOW")
