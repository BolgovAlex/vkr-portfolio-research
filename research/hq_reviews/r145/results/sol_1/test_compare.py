from fractions import Fraction as Q
import unittest

from api import FEE, compare, stock_upper
from publication import disclose
from run import feed, measure


def signal(x, c, e, demand):
    row = dict(x=x, c=c, e=e, D=demand, history=(Q(100000),))
    return dict(row, raw=feed.point(row, Q(1)), guard=feed.protect(row, demand),
                flat=feed.protect(row, feed.KEEP))


class CompareTest(unittest.TestCase):
    def test_both_cut_but_static_cash_fails_earlier_peak(self):
        trial = signal((Q(2, 25),) * 4, (Q(3, 40),) * 4, Q(0), Q(9, 10))
        flags, _ = measure(trial)
        result = compare(trial)
        self.assertTrue(result["unsafe"])
        self.assertEqual(flags["both_cut_unsafe"], 1)
        self.assertEqual(flags["raw_false_admit"], 0)
        self.assertEqual(result["shortfall"], Q(3, 20))
        self.assertEqual(result["extra_stock"], Q(3, 20) / (1 - FEE))
        self.assertEqual(result["upper"], trial["guard"]["plan"]["stock"])

    def test_purchase_branch_charges_mandatory_sale_and_net_buys(self):
        trial = signal((Q(2, 25),) * 4, (Q(1, 80),) * 4, Q(1, 10), Q(3, 4))
        bound = (Q(1, 4) - FEE * Q(1, 10) + FEE * Q(1, 20)) / (1 + FEE)
        self.assertEqual(compare(trial), dict(unsafe=False, shortfall=Q(0), extra_stock=Q(0), upper=bound))
        self.assertEqual(bound, trial["guard"]["plan"]["stock"])

    def test_boundary_and_impossibility_after_exit(self):
        equality = 1 - FEE * Q(1, 2)
        trial = signal((), (), Q(1, 2), equality)
        self.assertEqual(compare(trial)["upper"], 0)
        self.assertFalse(compare(trial)["unsafe"])
        stopped = signal((), (), Q(1, 2), equality + Q(1, 10**18))
        result = compare(stopped)
        self.assertEqual(result, dict(unsafe=True, shortfall=Q(1, 10**18), extra_stock=None, upper=None))
        stopped["flat"] = dict(status="STOP", plan=None)
        self.assertEqual(compare(stopped), dict(unsafe=None, shortfall=None, extra_stock=None, upper=None))

    def test_breakpoint_when_new_stock_equals_old_linked_stock(self):
        c, e = Q(1, 5), Q(1, 10)
        self.assertEqual(stock_upper(1 - c - FEE * e, c, e), c)


class PublicationTest(unittest.TestCase):
    def test_four_month_residual_from_a_previous_aggregate(self):
        prior = (0.25, 0.125) * 6
        rare = (0.03125,) * 4 + (0.0,) * 8
        updated = tuple(a + b for a, b in zip(prior, rare, strict=True))
        other = (0.0625, 0.0, 0.03125) * 4
        total = tuple(a + b for a, b in zip(updated, other, strict=True))
        visible = disclose(dict(updated=updated, other=other, total=total), (prior,), (True,) * 12)
        self.assertNotIn("updated", visible)
        self.assertFalse({"total", "other"} <= visible)
