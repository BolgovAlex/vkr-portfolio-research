from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r186 import feed
from r186.results.sol_1.api import compare, study


def fixture(delay, total):
    mid = Q(100)
    price = mid * (10000 + Q(total)) / 10003
    before_fee = 100 * (price - mid)
    return {
        "order_id": "TEST",
        "case_id": f"TEST-{delay}",
        "symbol": "TEST",
        "side": "BUY",
        "shares": 100,
        "offset_bp": 10,
        "signal_ns": 10,
        "arrival_ns": 10 + delay * 1_000_000,
        "delay_ms": delay,
        "signal_mid_usd": mid,
        "status": "FULL",
        "scope": "COMPLETE",
        "q_lo": 100,
        "q_hi": 100,
        "slippage_bps_arrival": 10000 * (price - mid) / mid,
        "pre_fee_usd": before_fee,
        "total_bps_signal": Q(total),
    }


class TestPairs(unittest.TestCase):
    def test_strict_budget_boundary_and_numeric_sort(self):
        gap = Q(1, 10**20)
        rows = [fixture(1000, 10 + gap), fixture(0, 10), fixture(100, 10)]
        with patch.object(feed, "cases", side_effect=AssertionError("Файлы закрыты")):
            result = compare(rows)
        self.assertTrue(result["all_positive"])
        self.assertTrue(result["all_full"])
        self.assertEqual([(r["early_ms"], r["late_ms"]) for r in result["pairs"]],
                         [(0, 100), (0, 1000), (100, 1000)])
        self.assertEqual(result["pairs"][1]["delta_t_bp"], str(gap))
        self.assertEqual(result["pairs"][1]["budget"]["t"], "pass_over")
        self.assertEqual(result["pairs"][0]["budget"]["t"], "pass_pass")

    def test_reject_is_exact_zero_quantity_and_visible_only_is_unknown(self):
        a = fixture(0, 8)
        b = dict(fixture(100, 12), status="UNKNOWN", scope="VISIBLE_ONLY", reason="DEPTH", q_lo=60)
        b["pre_fee_usd"] *= Q(3, 5)
        c = dict(
            fixture(1000, 0), status="REJECT", q_lo=0, q_hi=0,
            pre_fee_usd=Q(0), slippage_bps_arrival=None, total_bps_signal=None,
        )
        r = compare([a, b, c])
        self.assertFalse(r["all_positive"])
        self.assertFalse(r["all_full"])
        self.assertEqual([p["delta_q"] for p in r["pairs"]], [None, -100, None])
        self.assertTrue(all(p["delta_t_bp"] is None and p["budget"]["t"] is None for p in r["pairs"]))
        with self.assertRaisesRegex(ValueError, "^STOP"):
            compare([a, dict(b, shares=101), c])

    def test_published_sample_and_selection_identity(self):
        r = study()
        self.assertEqual((r["cases"], r["orders"]), (2592, 864))
        self.assertEqual((r["all_positive"]["orders"], r["all_full"]["orders"]), (746, 659))
        ends = r["zero_to_1000"]
        self.assertEqual(
            [ends[k] for k in ("positive_both", "positive_only_early", "positive_only_late", "positive_neither")],
            [746, 37, 4, 77],
        )
        self.assertEqual(ends["quantity_complete"]["n"], 774)
        common_t = ends["matched_deltas"]["metrics"]["t"]
        self.assertEqual(common_t["median_delta_bp"], "0")
        self.assertEqual((common_t["budget"]["pass_over"], common_t["budget"]["over_pass"]), (20, 2))
        self.assertEqual(r["opposite_a_t"]["n"], 50)
        empty = r["by_shares"]["100"]["zero_to_1000"]["changed_q"]["metrics"]["t"]
        self.assertEqual(empty["n"], 0)
        self.assertIsNone(empty["median_delta_bp"])
        for values in ends["selection_effect"].values():
            self.assertEqual(
                Q(values["unpaired_delta_bp"]),
                Q(values["matched_difference_of_medians_bp"]) + Q(values["net_selection_bp"]),
            )
