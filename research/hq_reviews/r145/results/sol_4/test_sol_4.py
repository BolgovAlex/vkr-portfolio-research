import sys
import unittest
from fractions import Fraction as Q
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r145 import feed
from r145.results.sol_4.analysis import cap_passes, examine, slippage_cap
from r145.results.sol_4.api import stress
from r145.results.sol_4.publication import publish_cut


def signal(x, c=None, e=Q(0), target=Q(3, 4)):
    row = {"x": x, "c": (Q(0),) * len(x) if c is None else c, "e": e, "D": target}
    row["guard"] = feed.protect(row, target)
    return row


class StressTest(unittest.TestCase):
    def test_original_cash_and_resized_plan(self):
        row = signal((Q(1, 10),) * 3)
        fresh = stress(row, 10, 10)
        approved = feed.point(row, fresh["scale"], 10, 10)
        fixed = feed.point(row, row["guard"]["plan"]["scale"], 10, 10)
        self.assertEqual(fresh["status"], "CUT")
        self.assertFalse(fresh["original_pass"])
        self.assertEqual(fresh["original_slack"], fixed["cash"] - row["D"])
        self.assertEqual(approved["cash"], Q(3, 4))
        self.assertEqual(approved["stock"], Q(250000, 1002001))

    def test_positive_price_limit_includes_exact_touch(self):
        x = (Q(1, 15),) * 3
        target = feed.point({"x": x, "c": (Q(0),) * 3, "e": Q(0)}, Q(1), 10, 1)["cash"]
        row = signal(x, target=target)
        ten = feed.protect(row, target, 10, 0)
        b = slippage_cap(row, ten["plan"])
        self.assertEqual(b["cap"], Q(1, 10000))
        self.assertTrue(cap_passes(b, 1))
        self.assertFalse(cap_passes(b, 5))
        self.assertEqual(feed.point(row, ten["plan"]["scale"], 10, 1)["cash"], target)
        examine(row)

    def test_zero_buffer_from_each_weight_limit(self):
        single = signal((Q(1, 5),), target=Q(3, 4))
        total = signal((Q(9, 100),) * 10, target=Q(1, 10))
        for row, constraint in ((single, "name"), (total, "stock")):
            ten = feed.protect(row, row["D"], 10, 0)["plan"]
            bound = slippage_cap(row, ten)
            self.assertEqual((bound["cap"], bound["binding"]), (Q(0), (constraint,)))
            self.assertTrue(cap_passes(bound, 0))
            self.assertFalse(cap_passes(bound, 1))

    def test_no_turnover_and_stop_distinct(self):
        row = signal((Q(1, 20),), c=(Q(1, 20),))
        bound = slippage_cap(row, feed.protect(row, row["D"], 10, 0)["plan"])
        self.assertEqual(bound["status"], "NO_TURNOVER")
        self.assertTrue(cap_passes(bound, 100))
        stopped = signal((Q(1, 20),), e=Q(1, 10), target=Q(1))
        self.assertEqual(stress(stopped, 10, 10), {
            "status": "STOP", "scale": None, "original_pass": None, "original_slack": None,
        })
        self.assertFalse(cap_passes(slippage_cap(stopped, None), 0))

    def test_exit_only_is_still_feasible(self):
        c = Q(1, 10)
        target = 1 - c * Q(10, 10000)
        row = signal((Q(1, 5),), c=(c,), target=target)
        at_ten = stress(row, 10, 0)
        self.assertEqual((at_ten["status"], at_ten["scale"]), ("CUT", Q(0)))
        self.assertEqual(stress(row, 10, 1)["status"], "STOP")

    def test_disclosure_blocks_small_difference_to_prior_aggregate(self):
        prior = (Q(1, 100),) * 6
        changed = (*prior[:-1], Q(2, 100))
        self.assertEqual(publish_cut(changed, 6, (prior,)), {
            "mean_cut_pp": None, "cut_support": 6, "cut_status": "DIFFERENCE_WITHHELD",
        })
        self.assertEqual(publish_cut(prior, 6)["mean_cut_pp"], 1.0)
        self.assertEqual(publish_cut((Q(0),) * 6, 6)["cut_status"], "LOW_SUPPORT")


if __name__ == "__main__":
    unittest.main()
