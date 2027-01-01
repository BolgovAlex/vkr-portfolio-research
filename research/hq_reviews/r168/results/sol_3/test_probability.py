"""Брайер, пороги и публикация на вымышленных наблюдениях"""

import unittest
from fractions import Fraction as Q
from math import inf, nextafter

from run import feed
from api import EPS, MEASURES, _supported, probability


def observation(month, y=-0.05, fee=0.015625, h=None, b=None):
    if h is None:
        h = (-0.06, -0.05, 0.0, 0.10)
    if b is None:
        b = (-0.04, -0.01, 0.02, 0.10)
    return dict(day=month, ready=True, books={"M": dict(samples=feed.laws(h, b), y=y, fee=fee)})


class ProbabilityTests(unittest.TestCase):
    def test_exact_brier_and_single_commission_return(self):
        rows = [observation(i) for i in range(5)]
        rows.append(dict(day=5, ready=False, books={"M": dict(samples=None, y=-0.1)}))
        result = probability(iter(rows))
        self.assertEqual((result["calendar"], result["active"], result["events"]), (6, 5, 5))
        self.assertEqual(
            result["scores"]["loss5"],
            dict(gain=-0.3125, pure=-0.75, diversity=0.0625, alerts=dict(H=5, B=0, MIX=5)),
        )
        self.assertEqual(
            result["scores"]["nonpositive"],
            dict(gain=-0.078125, pure=-0.1875, diversity=0.015625),
        )
        self.assertEqual(
            result["changed"], {
                "loss5": dict(actual=5, H=5, B=0, MIX=5),
                "nonpositive": dict(actual=0, H=5, B=5, MIX=5),
            },
        )

    def test_inclusive_event_and_alert_with_strict_neighbor(self):
        cut = -0.05
        above = nextafter(cut, inf)
        h, b = (cut,) + (0.01,) * 9, (above,) + (0.01,) * 9
        rows = [observation(0, y=cut, fee=0, h=h, b=b), observation(1, y=above, fee=0, h=h, b=b)]
        result = probability(rows)
        self.assertEqual(result["events"], 1)
        self.assertEqual(result["scores"]["loss5"]["alerts"], dict(H=2, B=0, MIX=0))
        self.assertEqual(result["changed"]["loss5"], dict.fromkeys(("actual", *feed.LAWS), 0))

    def test_return_fee_only_once_at_zero_cut(self):
        row = observation(0, y=-0.015625, fee=0.015625,
                          h=(-0.015625,), b=(0.02,))
        result = probability([row])
        self.assertEqual(result["changed"]["nonpositive"], dict.fromkeys(("actual", *feed.LAWS), 0))

    def test_distinct_support_and_epsilon(self):
        self.assertFalse(_supported((1, 1, 2, 3, 4), (Q(1),) * 5))
        self.assertFalse(_supported(range(5), (EPS,) * 5))
        self.assertTrue(_supported(range(5), (2 * EPS,) * 5))
        result = probability(observation(i) for i in range(4))
        for name in result["scores"]:
            self.assertTrue(all(result["scores"][name][k] is None for k in MEASURES))
        self.assertEqual(result["scores"]["loss5"]["alerts"]["H"], 4)

    def test_rare_recoverable_cross_threshold_difference_suppresses_both(self):
        same = dict(h=(-0.06, -0.05, 0.02, 0.10), b=(0.01, 0.02, 0.10, 0.20))
        rows = [observation(i, **same) for i in range(6)]
        rows.extend(observation(i) for i in range(6, 10))
        scores = probability(rows)["scores"]
        for name in scores:
            self.assertTrue(all(scores[name][k] is None for k in MEASURES))

        rows.append(observation(10))
        scores = probability(rows)["scores"]
        for name in scores:
            self.assertTrue(all(scores[name][k] is not None for k in MEASURES))


if __name__ == "__main__":
    unittest.main()
