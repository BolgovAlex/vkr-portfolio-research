from collections import defaultdict
from itertools import combinations_with_replacement
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r201 import feed
from r201.results.sol_4 import api


def _case(side, cap, width, n, ticks, q0=2):
    d, safe = feed.terms(side, 20_000)
    p0 = safe - d * cap
    g0 = q0 * p0
    return {
        "side": side, "mid2": 20_000, "d": d,
        "safe": safe, "p0": p0, "p10": p0 + d * width, "width": width, "cap": cap,
        "signal_ns": 0, "arrival_ns": 0, "delay_ms": 0, "symbol": "AMZN",
        "shares": 100, "q0": q0, "q10": q0 + n, "q_hi": 100,
        "g0": g0, "g10": g0 + n * p0 + d * ticks, "n": n, "ticks": ticks, "tail": True,
    }


class HiddenTailTest(unittest.TestCase):
    def test_strict_next_tick_on_buy_and_sell(self):
        for side in ("BUY", "SELL"):
            with self.subTest(side=side):
                edge = _case(side, cap=3, width=6, n=4, ticks=12)
                result = api.tail(edge)
                self.assertEqual((result["visible_hi"], result["outer_hi"], result["refined_hi"]), (6, 100, 6))
                self.assertEqual((result["full"], result["refined_full"]), ("UNKNOWN", "FAIL"))
                self.assertEqual(result["first_tail_tick_lower"], 4)
                self.assertFalse(result["tail_possible"])
                one_cent_inside = api.tail(_case(side, cap=3, width=6, n=4, ticks=8))
                self.assertEqual(one_cent_inside["first_tail_tick_lower"], 3)
                self.assertTrue(one_cent_inside["tail_possible"])

    def test_empty_interval_and_input_status(self):
        zero = _case("BUY", cap=0, width=3, n=0, ticks=0, q0=10)
        result = api.tail(zero)
        self.assertEqual(result["visible_lo"], 10)
        self.assertEqual(result["outer_hi"], 100)
        self.assertEqual(result["refined_hi"], 10)
        self.assertFalse(result["tail_possible"])
        self.assertTrue(api.tail(_case("BUY", cap=1, width=3, n=0, ticks=0))["tail_possible"])
        self.assertEqual(api.tail({})["status"], "UNKNOWN")
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.tail(dict(zero, q0=11))

    def test_exact_visible_bounds_under_minimum_distinct_support(self):
        for n in range(5):
            for top in range(1, 6):
                samples = defaultdict(list)
                for seq in combinations_with_replacement(range(1, top + 1), n):
                    samples[sum(seq)].append(seq)
                for total, seqs in samples.items():
                    for cap in range(top + 1):
                        for distinct in range(6):
                            inside = [sum(x <= cap for x in s) for s in seqs if len(set(s)) >= distinct]
                            expected = (min(inside), max(inside)) if inside else None
                            self.assertEqual(api._visible(n, total, cap, top, distinct), expected)

    def test_published_counts_and_compact_witness(self):
        result = api.study()
        summary = result["summary"]
        self.assertEqual(len(result["cases"]), 864)
        totals = summary["overall"]
        self.assertEqual((totals["unknown_depth"], totals["blocked_tail"], totals["strict_changes_full"]), (116, 70, 16))
        self.assertEqual((totals["ten_blocks_possible_tail"], totals["ten_reduces_hi"]), (10, 66))
        self.assertEqual(summary["all_delays"]["strict"], {"PASS": 200, "FAIL": 52, "UNKNOWN": 36})
        examples = summary["examples"]
        blocked = examples["strict_blocks_outer"]
        self.assertEqual((blocked["outer_hi"], blocked["refined_hi"]), (2000, 1421))
        ten = examples["ten_blocks_tail"]
        self.assertEqual(ten["first_tail_tick_lower"], ten["cap"])
        self.assertEqual(ten["ten_prices"]["first_tail_tick_lower"], ten["cap"] + 1)
        self.assertEqual(ten["ten_prices"]["refined_full"], "FAIL")

        example = examples["tail_changes_full"]
        witness = example["witness"]
        levels = witness["visible_increments"]
        self.assertEqual(witness["condition"], "EXACT_TEN_PRICES")
        self.assertEqual(len(levels), 9)
        self.assertEqual(sum(qty for _, qty in levels), example["n"])
        self.assertEqual(sum(tick * qty for tick, qty in levels), example["ticks"])
        self.assertEqual(witness["cheap_tail_price_cents"], example["safe_cents"])
        self.assertEqual(witness["dear_tail_price_cents"], example["safe_cents"] + 1)
        self.assertEqual((witness["fills_at_safe"], witness["fills_when_tail_outside_safe"]), (2000, 1446))
