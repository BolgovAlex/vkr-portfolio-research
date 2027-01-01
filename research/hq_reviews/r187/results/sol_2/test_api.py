from copy import deepcopy
from fractions import Fraction
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve()
sys.path[:0] = [str(HERE.parents[3]), str(HERE.parent)]

import api
from r187 import feed


def _synthetic(grid):
    s = {"symbol": "TEST", "signal_ns": 10, "side": "BUY", "mid_usd": Fraction("2.50")}
    orders = {}
    for offset, bounds in zip(feed.OFFSETS, grid, strict=True):
        order_id = f"TEST-{offset}"
        orders[offset] = [
            {
                "symbol": s["symbol"], "signal_ns": s["signal_ns"], "side": s["side"],
                "signal_mid_usd": s["mid_usd"], "shares": 100, "offset_bp": offset,
                "delay_ms": delay, "q_lo": lo, "q_hi": hi,
                "scope": "COMPLETE" if lo == hi else "VISIBLE_ONLY",
                "case_id": f"{order_id}-{delay}", "order_id": order_id,
            }
            for delay, (lo, hi) in zip(feed.DELAYS, bounds, strict=True)
        ]
    return {"task_id": "TEST-100", "shares": 100, "signal": s, "orders": orders}


class ResidualTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tasks = {t["task_id"]: t for t in feed.tasks()}

    def test_quantity_zero_can_fail_price_budget(self):
        t = self.tasks["AMZN-36000-BUY-500"]
        before = deepcopy(t)
        with patch.object(feed, "tasks", side_effect=AssertionError("чтение исходов")):
            r = api.residual(t)
        self.assertEqual(t, before)
        self.assertEqual([r["by_offset"][str(o)]["worst_hi"] for o in feed.OFFSETS], [400, 9, 0])
        self.assertEqual(r["by_offset"]["0"]["worst_hi_usd"], "89704")
        self.assertEqual(r["by_offset"]["10"]["worst_hi_usd"], "100917/50")
        self.assertEqual((r["best_lo"], r["best_hi"]), (0, 0))
        self.assertEqual(feed.any_of(feed.fixed(t).values()), feed.FAIL)

    def test_unknown_depth_keeps_both_endpoints(self):
        r = api.residual(self.tasks["AMZN-52200-BUY-10000"])
        self.assertEqual((r["best_lo"], r["best_hi"], r["best_hi_usd"]), (0, 9652, "106830749/50"))
        at_zero_delay = r["by_offset"]["10"]["by_delay"]["0"]
        self.assertEqual((at_zero_delay["lo"], at_zero_delay["hi"], at_zero_delay["scope"]),
                         (0, 9652, "VISIBLE_ONLY"))
        self.assertEqual((r["adaptive"]["worst_lo"], r["adaptive"]["worst_hi"]), (0, 9652))

    def test_fixed_and_hindsight_differ_on_synthetic_quantity_grid(self):
        full, small = (100, 100), (20, 20)
        t = _synthetic(((full, small, small), (small, full, small), (small, small, full)))
        r = api.residual(t)
        self.assertEqual((r["best_lo"], r["best_hi"], r["best_hi_usd"]), (80, 80, "200"))
        self.assertEqual((r["adaptive"]["worst_lo"], r["adaptive"]["worst_hi"]), (0, 0))

    def test_worst_endpoints_can_come_from_different_delays(self):
        full = (100, 100)
        t = _synthetic((((90, 90), (10, 100), full), (full, full, full), (full, full, full)))
        r = api.residual(t)["by_offset"]["0"]
        self.assertEqual((r["worst_lo"], r["worst_hi"]), (10, 90))
        self.assertEqual((r["worst_lo_usd"], r["worst_hi_usd"]), ("25", "225"))

    def test_incomplete_or_inconsistent_grid_stops(self):
        t = deepcopy(self.tasks["AMZN-36000-BUY-500"])
        t["orders"][0].pop()
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.residual(t)
        t = deepcopy(self.tasks["AMZN-36000-BUY-500"])
        t["orders"][0][1]["q_hi"] = 501
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.residual(t)
        self.assertIsNone(api._distribution([])["ZERO"]["pct"])

    def test_published_summary_counts_and_endpoint_comparison(self):
        r = api.study()
        self.assertEqual(r["tasks"], 288)
        hist = r["overall"]["fixed_best"]
        self.assertEqual([hist[k]["count"] for k in ("ZERO", "MANDATORY", "UNKNOWN")], [242, 0, 46])
        self.assertEqual(hist["ZERO"]["denominator"], 288)
        self.assertEqual(r["budget_given_fixed_zero"]["not_proven"], {
            "count": 15, "denominator": 242, "pct": "750/121",
        })
        self.assertEqual(r["budget_given_fixed_zero"]["FAIL"]["count"], 15)
        cmp = r["adaptive_vs_fixed"]
        self.assertEqual(cmp["same_bounds"]["count"], 288)
        self.assertEqual(cmp["same_exact"]["count"], 242)
        self.assertEqual(cmp["fixed_offset_matches_best"]["100"]["count"], 288)
