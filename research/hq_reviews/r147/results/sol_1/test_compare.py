from fractions import Fraction as Q
import unittest

from api import compare
from run import EPS, feed, measure, protected_span, supported


def plan_for(a, remaining=Q(187, 200), e=Q(0)):
    row = dict(c=(Q(0),) * len(a), e=e, x=a, due=Q(0), remaining=remaining)
    return feed.pair(row)


class CompareTests(unittest.TestCase):
    def test_strict_gain_and_same_stock_check(self):
        large, small = Q(9, 100), Q(3, 100)
        p = plan_for((large, small))
        keep = Q(3, 4) * Q(999, 1000)
        spent = Q(1001, 1000)
        room = Q(13, 200)
        ray = (large + small) * room / (spent * (large + small) - keep * small)
        clip = small + (room - (spent - keep) * small) / spent
        comparison = compare(p)
        self.assertEqual(p["ray"]["stock"], ray)
        self.assertEqual(p["clip"]["stock"], clip)
        self.assertEqual(comparison["extra"], clip - ray)
        self.assertEqual(comparison["left"], large + small - clip)
        self.assertEqual(comparison["largest_drop"], Q(3, 4) * ray - (clip - small))
        analysis = measure(p)
        self.assertEqual(analysis["equal_stock_drop_pp"], small - ray / 4)
        self.assertEqual(analysis["geometry"], "heterogeneous_targets")
        self.assertEqual(analysis["fewer_reduced_positions"], 1)

    def test_equal_positive_targets_full_and_cash_boundary(self):
        same = (Q(9, 100), Q(0), Q(9, 100))
        mixed = (Q(9, 100), Q(3, 100))
        for pair, expected in (
            (plan_for(same), "equal_positive_targets"),
            (plan_for(mixed, Q(3, 4)), "full"),
            (plan_for(mixed, Q(1)), "cash_only"),
        ):
            with self.subTest(expected=expected):
                result = measure(pair)
                self.assertEqual(result["geometry"], expected)
                self.assertEqual(result["extra_pp"], Q(0))
                self.assertEqual(result["equal_stock_drop_pp"], Q(0))
        self.assertEqual(plan_for(mixed, Q(1))["clip"]["stock"], 0)

    def test_stop_precedes_reading_missing_plans(self):
        self.assertEqual(
            compare({"status": "STOP"}),
            dict(status="STOP", extra=None, left=None, largest_drop=None),
        )
        self.assertIsNone(measure(plan_for((Q(9, 100),), Q(1), Q(1, 10))))

    def test_small_recoverable_difference(self):
        base = (Q(1),) * 32
        sparse = tuple(
            Q(2) if i in {0, 5, 12, 31} else Q(1) for i in range(len(base))
        )
        spread = tuple(Q(i, 100) for i in range(len(base)))
        self.assertTrue(supported(sparse))
        self.assertFalse(protected_span([base, sparse]))
        self.assertTrue(protected_span([base, spread, tuple(x + 2 for x in spread)]))
        self.assertFalse(supported([EPS] * 4 + [2 * EPS] * 4))


if __name__ == "__main__":
    unittest.main()
