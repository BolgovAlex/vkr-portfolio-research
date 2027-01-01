"""Авторские проверки общего отступа, неопределенности и размера"""

from copy import deepcopy
from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r187 import feed
from r187.results.sol_4.api import _fixed, _maxima, _prefix, _protected_offset, capacity, study


def group(states):
    signal = dict(signal_id="TEST", symbol="TEST", signal_ns=1_000_000_000, side="BUY")
    tasks = []
    for size in feed.SIZES:
        orders = {}
        for offset in feed.OFFSETS:
            order_id = f"TEST-{size}-{offset}"
            cases = []
            for delay, state in zip(feed.DELAYS, states.get((size, offset), (feed.FAIL,) * 3), strict=True):
                complete = state != feed.UNKNOWN
                quantity = {feed.PASS: size, feed.FAIL: 0, feed.UNKNOWN: size - 1}[state]
                cases.append(dict(
                    order_id=order_id,
                    symbol=signal["symbol"],
                    side=signal["side"],
                    signal_ns=signal["signal_ns"],
                    arrival_ns=signal["signal_ns"] + delay * 1_000_000,
                    shares=size,
                    offset_bp=offset,
                    delay_ms=delay,
                    scope="COMPLETE" if complete else "VISIBLE_ONLY",
                    q_lo=quantity,
                    q_hi=quantity if complete else size,
                    total_bps_signal=Fraction(10) if quantity else None,
                ))
            orders[offset] = cases
        tasks.append(dict(signal=signal, shares=size, orders=orders))
    return tasks


class CapacityTests(unittest.TestCase):
    def test_prefix_preserves_unknown_and_requires_a_common_offset(self):
        p, u = feed.PASS, feed.UNKNOWN
        tasks = group({
            (100, 0): (p, p, p),
            (100, 10): (p, u, p),
            (500, 10): (p, p, p),
            (2000, 100): (p, p, u),
        })
        result = capacity(list(reversed(tasks)))
        self.assertEqual(result["by_size"], {"100": p, "500": p, "2000": u, "10000": feed.FAIL})
        self.assertEqual((result["verified_shares"], result["possible_shares"]), (500, 2000))
        self.assertEqual(result["common_offsets"], [])
        _, _, fixed = _fixed(tasks)
        self.assertEqual(_maxima(_prefix(fixed)), (100, 500))

    def test_one_failed_delay_overrides_unknown_and_empty_maxima(self):
        p, f, u = feed.PASS, feed.FAIL, feed.UNKNOWN
        result = capacity(group({(100, 0): (p, u, f)}))
        self.assertEqual(result["by_size"]["100"], f)
        self.assertIsNone(result["verified_shares"])
        self.assertIsNone(result["possible_shares"])

    def test_common_offsets_for_all_four_at_exact_budget(self):
        tasks = group({(size, 10): (feed.PASS,) * 3 for size in feed.SIZES})
        snapshot = deepcopy(tasks)
        result = capacity(tasks)
        self.assertEqual(result["common_offsets"], [10])
        self.assertEqual((result["verified_shares"], result["possible_shares"]), (10000, 10000))
        self.assertEqual(tasks, snapshot)

    def test_wrong_arrival_stops(self):
        tasks = group({})
        tasks[0]["orders"][0][1]["arrival_ns"] += 1
        with self.assertRaisesRegex(ValueError, "^STOP$"):
            capacity(tasks)

    def test_protected_prices_include_actual_fee_and_tie_break(self):
        for side, prices in (
            ("BUY", ("100.06", "100.07", "101")),
            ("SELL", ("99.93", "99.93", "99.00")),
        ):
            with self.subTest(side=side):
                limits = dict(zip(feed.OFFSETS, map(Fraction, prices), strict=True))
                self.assertEqual(_protected_offset(dict(side=side, limits=limits, mid_usd=Fraction(100))), 0)

    def test_saved_panel(self):
        result = study()
        self.assertEqual(result["signals"], 72)
        self.assertEqual(result["verified_max_counts"], {"100": 3, "500": 17, "2000": 2, "10000": 46, "NONE": 4})
        self.assertEqual(result["higher_max_not_ruled_out"], 14)
        self.assertEqual(result["reduction_from_largest"], {
            "from_fail": 8, "from_unknown": 14, "recovered": 22, "largest_not_pass": 26,
            "fraction_of_largest_not_pass": "11/13",
        })
        self.assertEqual(result["common_verified_max_reduced"], 0)
        self.assertEqual(result["common_possible_max_reduced"], 0)
        for key, pairs in (("all_delays", 819), ("one_delay", 2555)):
            self.assertEqual(result["implications"][key]["smaller"], {"PASS": pairs, "FAIL": 0, "UNKNOWN": 0})
        for cell in result["by_size"]:
            self.assertEqual(sum(cell["offset_outcomes"].values()), cell["fixed_offsets"])


if __name__ == "__main__":
    unittest.main()
