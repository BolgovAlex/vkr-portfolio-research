import sys
import unittest
from fractions import Fraction as Q
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r146 import feed
from r146.results.sol_4.analysis import aggregate, examine, fixed_loss
from r146.results.sol_4.api import _trial, reprice
from r146.results.sol_4.publication import publish


def signal(x=(Q("0.08"),) * 3, due=Q("0.87970"), remaining=Q("0.87964"), e=Q(0)):
    row = {"x": x, "c": (Q(0),) * len(x), "e": e, "due": due, "remaining": remaining}
    main = feed.size(row)
    wipe = feed.size(row, m=feed.ONE)
    return row | {"guard": main["plan"], "cap": main["cap"], "status": main["status"], "wipe": wipe["plan"]}


class RepriceTest(unittest.TestCase):
    def test_exact_split_and_earliest_obligation(self):
        row = signal()
        self.assertEqual(row["status"], "FULL")
        _, fixed, slacks = _trial(row, 10)
        loss = fixed_loss(row, 10, fixed, slacks)
        self.assertEqual(loss, {"now": Q("0.00024024"), "exit": Q("0.00011988")})
        self.assertEqual(slacks[0], Q("0.00006") - loss["now"])
        self.assertEqual(slacks[1], -(loss["now"] + loss["exit"]))
        _, one_fixed, one_slacks = _trial(row, 1)
        self.assertGreater(one_slacks[0], 0)
        self.assertLess(one_slacks[1], 0)
        self.assertLess(one_slacks[0] - feed.sale_cost(10, 1) * Q("0.12"), 0)
        self.assertEqual(fixed_loss(row, 1, one_fixed, one_slacks)["exit"], Q("0.000011988"))

    def test_reprice_restores_exact_touch_with_smaller_stock(self):
        row = signal()
        out = reprice(row, 10)
        self.assertEqual(set(out), {"status", "scale", "stock", "fixed_min"})
        self.assertEqual((out["status"], out["fixed_min"]), ("CUT", -Q("0.00036012")))
        self.assertLess(out["stock"], row["guard"]["stock"])
        newer = feed.point(row, out["scale"], 10, 10)
        self.assertEqual(feed.slacks(row, newer, 1, feed.SHOCK, feed.sale_cost(10, 10))[1], 0)
        self.assertGreater(out["stock"], feed.size(row, m=feed.ONE, slip_bp=10)["plan"]["stock"])

    def test_no_survivor_means_no_second_loss(self):
        row = signal((Q("0.08"),), Q("0.75"), Q("0.75"))
        examined = examine(row)
        for step in examined["steps"].values():
            self.assertEqual(step["guard"]["plan"], step["wipe"]["plan"])
            self.assertEqual(step["loss"]["exit"], 0)

    def test_stop_keeps_unknown_fixed_margin(self):
        row = signal((), due=Q("0.75"), remaining=Q(1), e=Q("0.10"))
        self.assertEqual(reprice(row, 10), {"status": "STOP", "scale": None, "stock": None, "fixed_min": None})

    def test_failure_intersections_are_counted_once(self):
        case = examine(signal())
        one, one_patterns = aggregate((case,), "H", 1)
        ten, ten_patterns = aggregate((case,), "H", 10)
        self.assertEqual((one["fixed_fail"], one["fail_D1"], one["fail_D2"]), (1, 0, 1))
        self.assertEqual(one_patterns[0]["pattern"], "D2")
        self.assertEqual((ten["fixed_fail"], ten["fail_D1"], ten["fail_D2"], ten["multiple_fail"]), (1, 1, 1, 1))
        self.assertEqual(ten_patterns[0]["pattern"], "D1+D2")

    def test_open_aggregate_hides_one_month_residue_against_prior(self):
        old = (Q("0.01"),) * 6
        candidate = (*old[:-1], Q("0.02"))
        self.assertEqual(publish(candidate, 6, (old,)), {
            "mean_pp": None, "support": 6, "status": "DIFFERENCE_WITHHELD",
        })
        self.assertEqual(publish(old, 6)["mean_pp"], 1.0)


if __name__ == "__main__":
    unittest.main()
