import sys
import unittest
from fractions import Fraction as Q
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r147 import feed
from r147.results.sol_4.analysis import aggregate, examine, fixed_loss
from r147.results.sol_4.api import reprice
from r147.results.sol_4.publication import Disclosure


def signal():
    x = (Q("0.095"),) * 6 + (Q("0.055"),) * 3
    c = (Q(0),) * 8 + (Q("0.054"),)
    row = {"x": x, "c": c, "e": Q(0), "due": Q(0), "remaining": Q(3, 4), "ready": True}
    return row | feed.pair(row)


class RepriceTest(unittest.TestCase):
    def test_api_matches_common_cap_and_exact_cost_gap(self):
        row = signal()
        out = reprice(row)
        plans = feed.pair(row, 100)
        clip, ray = plans["clip"], plans["ray"]
        self.assertEqual(set(out), {"status", "extra", "fixed_min", "cost_gap"})
        self.assertEqual(out["status"], plans["status"])
        self.assertGreater(out["extra"], 0)
        self.assertEqual(out["extra"], clip["stock"] - ray["stock"])
        self.assertEqual(out["fixed_min"], min(feed.point(row, row["clip"]["q"], 100)["margins"]))
        u, v = Q("0.01101"), Q("0.01099")
        self.assertEqual(out["cost_gap"], u * (clip["buys"] - ray["buys"]) + v * (clip["sells"] - ray["sells"]))
        self.assertTrue(all(q <= a for q, a in zip(clip["q"], plans["a"], strict=True)))

    def test_sale_switches_to_purchase_between_methods(self):
        row = signal()
        case = examine(row)
        old = row["c"][-1]
        self.assertLess(case["new"]["ray"]["q"][-1], old)
        self.assertGreater(case["new"]["clip"]["q"][-1], old)
        self.assertEqual(case["between"], (False, True))
        stats, _ = aggregate((case,), "H")
        self.assertEqual(stats["ray_sell_clip_buy"], 1)
        self.assertEqual(case["effects"]["extra"], case["effects"]["buys_gap"] - case["effects"]["sells_gap"])

    def test_fixed_loss_keeps_future_sale_out_of_nearest_deadline(self):
        row = signal()
        case = examine(row)
        clip0, stressed = row["clip"], case["fixed"]["clip"]
        drops = fixed_loss(clip0, stressed)
        self.assertGreater(drops["exit"], 0)
        self.assertEqual(clip0["margins"][0] - stressed["margins"][0], drops["now"])
        self.assertEqual(clip0["margins"][1] - stressed["margins"][1], drops["now"] + drops["exit"])

    def test_new_stop_and_frozen_failure_kept_separate(self):
        row = {"x": (), "c": (), "e": Q("0.1"), "due": Q("0.75"), "remaining": Q("0.9995"), "ready": False}
        row |= feed.pair(row)
        self.assertEqual(row["status"], "FULL")
        self.assertEqual(reprice(row), {"status": "STOP", "extra": None, "fixed_min": None, "cost_gap": None})
        case = examine(row)
        result, patterns = aggregate((case,), "H")
        self.assertEqual((result["new_stop"], result["paired"], result["clip_fixed_fail"]), (1, 0, 1))
        self.assertEqual({r["pattern"] for r in patterns}, {"D2"})

    def test_disclosure_blocks_lone_month_recoverable_from_two_totals(self):
        a = (Q(1, 100),) * 16
        b = tuple(Q(i, 1000) for i in range(16))
        safe = tuple(x + y for x, y in zip(a, b, strict=True))
        one_extra = (*safe[:-1], safe[-1] + Q(1, 1000))
        guard = Disclosure((a, b))
        self.assertEqual(guard.expose(safe, 16)["status"], "OK")
        result = Disclosure((a, b)).expose(one_extra, 16)
        self.assertEqual(result["status"], "DIFFERENCE_WITHHELD")
        self.assertIsNone(result["mean_pp"])


if __name__ == "__main__":
    unittest.main()
