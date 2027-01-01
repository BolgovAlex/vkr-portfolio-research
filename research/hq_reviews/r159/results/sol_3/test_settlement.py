"""Авторские проверки на вымышленных состояниях"""

from math import fsum
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r159 import feed
from api import cash_ceiling, settlement
from run import Stop, report


def signal(alpha, cash, size=0.2):
    rotating = (size / 4,) * 4
    permanent = (0.048,) * 10
    zeros = (0.0,) * 4
    c = rotating + permanent + zeros
    z = zeros + permanent + rotating
    return dict(c=c, e=fsum((1.0, -cash, *(-v for v in c))), t=feed.RATE,
                y=c, z=z, P=size, N=size, lambdas={"joint": alpha})


class SettlementTests(unittest.TestCase):
    def test_summed_cash_can_cover_spend_but_not_target_turnover(self):
        rows = feed.planned((signal(1.0, 0.04), signal(0.6, 0.30)))
        results = settlement(rows)
        books = tuple(feed.funding(row, "joint") for row in rows)
        cash = fsum(b["cash_before"] for b in books)
        spend = fsum((1 + feed.RATE) * b["buys"] for b in books)
        self.assertGreater(cash, spend)
        self.assertEqual(results["empty"], 0)
        self.assertEqual(results["before"], dict.fromkeys(feed.RULES, 1))
        self.assertFalse(results["subset_feasible"])

    def test_cash_shortage_switches_between_joint_and_fixed(self):
        rows = feed.planned((signal(0.9, 0.13), signal(0.1, 0.08)))
        for row in rows:
            row.update(net=object(), ratios=object())
        results = settlement(rows)
        self.assertEqual(results["only_joint"], 1)
        self.assertEqual(results["only_fixed"], 1)
        self.assertEqual(results["before"], dict.fromkeys(feed.RULES, 1))
        self.assertEqual(results["half_sales"], dict.fromkeys(feed.RULES, 0))
        self.assertTrue(results["subset_feasible"])

    def test_no_variable_trade_still_requires_cash_for_fixed_purchase(self):
        current = (0.074,) * 10 + (0.0,)
        y = current[:-1] + (0.03,)
        blocked = dict(c=current, e=0.25, t=feed.RATE, y=y, z=y,
                       P=0.03, N=0.0, lambdas={"joint": 0.9})
        rows = feed.planned((signal(0.9, 0.13), signal(0.1, 0.08), blocked))
        self.assertEqual(rows[-1]["d"], 0)
        self.assertIsNone(cash_ceiling(rows[-1], feed.funding(rows[-1], "joint")))
        result = settlement(rows)
        self.assertEqual(result["empty"], 1)
        self.assertTrue(result["subset_feasible"])

    def test_positive_variable_trade_cannot_repair_short_y(self):
        c = (0.075,) * 10 + (0.0, 0.0)
        y = (0.055,) + c[1:10] + (0.02, 0.0)
        z = (0.055, 0.025) + c[2:10] + (0.02, 0.05)
        blocked = dict(c=c, e=0.24, t=feed.RATE, y=y, z=z, P=0.05, N=0.05,
                       lambdas={"joint": 1.0})
        rows = feed.planned((signal(0.0, 0.04), blocked))
        result = settlement(rows)
        self.assertEqual(result["empty"], 1)
        self.assertTrue(result["subset_feasible"])

    def test_equality_at_the_cash_limit(self):
        needed = (1 + feed.RATE) * 0.2 * 0.7
        (row,) = feed.planned((signal(0.7, needed),))
        result = settlement((row,))
        self.assertEqual(result["before"]["joint"], 0)
        self.assertTrue(result["subset_feasible"])
        self.assertAlmostEqual(cash_ceiling(row, feed.funding(row, "joint")), 0.7, places=8)
        less = feed.planned((signal(0.7, needed - 100 * feed.EPS),))
        self.assertFalse(settlement(less)["subset_feasible"])

    def test_half_access_is_of_net_sales(self):
        (row,) = feed.planned((signal(1.0, 0.0806, size=0.3),))
        funding = feed.funding(row, "joint")
        self.assertAlmostEqual(funding["cash_before"] + 0.5 * funding["sales"],
                               (1 + feed.RATE) * funding["buys"])
        self.assertEqual(settlement((row,))["half_sales"]["joint"], 1)

    def test_calendar_rejects_missing_rows(self):
        with self.assertRaises(Stop):
            report(())
