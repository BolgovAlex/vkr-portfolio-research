from fractions import Fraction as Q
import unittest

from api import compare, feed
from publication import disclose
from run import edge_category, measure, prior_cut_difference


def signal(x=(Q(9, 100),) * 8, *, due=Q(0), remaining=Q(3, 4), e=Q(0)):
    row = dict(x=x, c=(Q(0),) * len(x), e=e, due=due, remaining=remaining)
    main = feed.size(row, 1, feed.SHOCK, 10, 0)
    return dict(row, cap=main["cap"], guard=main["plan"], status=main["status"],
                edge=feed.tolerance(row, main["cap"], 1, feed.sale_cost(10, 0)),
                wipe=feed.size(row, 1, feed.ONE, 10, 0)["plan"])


class CompareTest(unittest.TestCase):
    def test_limit_decreases_with_concentration(self):
        trial = signal()
        plans, values = measure(trial)
        self.assertEqual([p["status"] for p in plans], ["FULL", "FULL", "CUT"])
        self.assertEqual([round(float(100 * p["edge"]), 2) for p in plans], [34.56, 25.21, 12.74])
        self.assertGreater(values["drop_12"], 0)
        self.assertEqual(values["drop_01"], 0)

    def test_exact_touch_and_sale_cost_only_on_later_duty(self):
        row = signal()
        cap = row["cap"]
        surviving = feed.surviving(row, cap, 1) * (1 - feed.SHOCK)
        edge = cap["cash"] + surviving
        due_now = signal(due=edge)
        self.assertEqual(edge_category(compare(due_now, 1)["edge"]), "at_25")
        self.assertEqual(compare(due_now, 1)["status"], "FULL")
        self.assertEqual(compare(signal(remaining=edge), 1)["status"], "CUT")
        self.assertEqual(edge_category(compare(signal(due=edge + Q(1, 10**18)), 1)["edge"]), "below_25")

    def test_empty_remainder_does_not_turn_missing_edge_into_stop(self):
        self.assertEqual(compare(signal(x=(Q(1, 20),)), 1)["edge"], 1)
        p = compare(signal(x=(Q(1, 20),), remaining=Q(99, 100)), 1)
        self.assertIsNone(p["edge"])
        self.assertEqual(p["status"], "CUT")
        p = compare(signal(remaining=Q(1), e=Q(1, 10)), 2)
        self.assertEqual(p, dict(edge=None, status="STOP", scale=None, stock=None))

    def test_certificate_for_previously_published_cut(self):
        row = signal()
        old = feed.old.protect(row, row["remaining"], 3, 0)["plan"]
        old_cut = sum(row["x"]) - old["stock"]
        present_cut = row["cap"]["stock"] - row["wipe"]["stock"]
        self.assertGreater(abs(present_cut - old_cut), Q(1, 10**10))
        self.assertTrue(prior_cut_difference(row))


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
