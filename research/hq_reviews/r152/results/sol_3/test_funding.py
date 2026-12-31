"""Авторские проверки на вымышленных платежах и вкладах"""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r152 import feed
from api import EPS, FEE, Payment, funding
from run import summarize, supported_contrasts, threshold_interval


def synthetic(day, exit_value, h, b, ready=True):
    c = (0.0,) * 8 if ready else ()
    w = dict(E=(0.1,) * 8 if ready else (), HALF=(0.05,) * 8 if ready else ())
    points = {k: feed.point(c, exit_value, weights) for k, weights in w.items()}
    return dict(day=day, ready=ready, c=c, e=exit_value, w=w, points=points, choice=dict(H=h, B=b), y=object())


class FundingTests(unittest.TestCase):
    def test_exact_half_boundary_and_both_commissions(self):
        pay = Payment(0.10060, (1 + FEE) * 0.35, (1 - FEE) * 0.5)
        self.assertAlmostEqual(pay.minimum(), 0.5)
        self.assertFalse(pay.permits(0))
        self.assertFalse(pay.permits(0.25))
        self.assertTrue(pay.permits(0.5))

    def test_no_sales_and_tolerance_are_separate_from_impossibility(self):
        self.assertEqual(Payment(0.1, 0.1, 0).minimum(), 0)
        self.assertEqual(Payment(0, EPS, 0).minimum(), 0)
        self.assertIsNone(Payment(0, EPS * 1.01, 0).minimum())
        self.assertIsNone(Payment(0.1, 0.41, 0.30).minimum())

    def test_switch_counts_keep_fixed_choices_and_ignore_outcome(self):
        rows = (
            synthetic(0, 0.50, "HALF", "E"),
            synthetic(1, 0.70, "E", "E"),
            synthetic(2, 0.40, "HALF", "HALF", ready=False),
        )
        self.assertEqual(funding(rows), dict(H=1, B=2, E=2, HALF=1, common=1, changed=1))
        report = summarize(rows, feed, (0, 1, 2), 2)
        self.assertEqual(report["scope"], dict(months=3, active=2, switches=1, switches_to_E=1))
        self.assertEqual(report["paired"][0]["switches_only_one"], 1)
        self.assertEqual(report["paired"][-1]["both"], 3)
        self.assertEqual(report["paired"][-1]["switches_both"], 1)
        self.assertEqual(report["fixed_threshold_gap"]["status"], "SUPPRESSED")

    def test_privacy_rejects_individually_supported_bounds_with_sparse_difference(self):
        common = (0.1,) * 8
        other = (0.2,) + common[1:]
        self.assertFalse(supported_contrasts((common, other)))
        self.assertTrue(supported_contrasts((common, (0.2,) * 8)))
        self.assertTrue(supported_contrasts((common, common)))

    def test_shared_interval_and_unknown_full_threshold(self):
        data = tuple((i % 13) / 1000 for i in range(len(feed.DAYS) - 1))
        view = threshold_interval(data, feed)
        self.assertEqual(view["status"], "OK")
        self.assertAlmostEqual(view["mean_pp"], 100 * sum(data) / len(data), places=5)
        self.assertLess(view["low_pp"], view["mean_pp"])
        self.assertLess(view["mean_pp"], view["high_pp"])
        self.assertEqual(threshold_interval((None, *data[1:]), feed)["status"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
