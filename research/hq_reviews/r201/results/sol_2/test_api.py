import sys
import unittest
from collections import defaultdict
from fractions import Fraction
from itertools import combinations_with_replacement
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from api import _task, threshold
from r201 import feed


def example(total, *, q0=96, n=4, side="BUY", width=5, cap=2, q_hi=None, delay=0):
    mid2 = 20_000
    direction, safe = feed.terms(side, mid2)
    p0 = safe - direction * cap
    q10 = q0 + n
    if q_hi is None:
        q_hi = q10
    return {
        "side": side,
        "symbol": "MSFT",
        "d": direction,
        "safe": safe,
        "p0": p0,
        "p10": p0 + direction * width,
        "cap": cap,
        "width": width,
        "mid2": mid2,
        "signal_ns": 10,
        "arrival_ns": 10 + delay * 1000000,
        "delay_ms": delay,
        "shares": 100,
        "q0": q0,
        "q10": q10,
        "q_hi": q_hi,
        "g0": q0 * p0,
        "g10": q10 * p0 + direction * total,
        "n": n,
        "ticks": total,
        "tail": q_hi > q10,
    }


class ThresholdTests(unittest.TestCase):
    def test_exact_purchase_budget_and_possible_vs_certain(self):
        c = example(10)
        r = threshold(c)
        self.assertEqual((r["possible_cents"], r["certain_cents"]), (10007, 10009))
        self.assertEqual(r["possible_bp"], "100021/10000")
        self.assertEqual(r["certain_extra_bp"], "20027/10000")
        self.assertEqual(r["certain_extra_cents"], "20027/100")
        self.assertEqual((r["visible_lo"], r["visible_hi"], r["full"]), (97, 99, "FAIL"))
        self.assertEqual(r["possible_witness"], [[2, 2], [3, 2]])
        self.assertEqual(r["certain_witness"], [[1, 1], [2, 2], [5, 1]])

    def test_sale_direction_and_inclusion_of_boundary_tick(self):
        c = example(10, side="SELL")
        r = threshold(c)
        self.assertEqual((r["possible_cents"], r["certain_cents"]), (9992, 9990))
        self.assertEqual(Fraction(r["possible_bp"]), Fraction("10.9976"))
        possible_at_boundary = threshold(example(8, side="SELL"))
        self.assertEqual(possible_at_boundary["possible_cents"], c["safe"])
        self.assertEqual(possible_at_boundary["visible_hi"], 100)
        self.assertEqual(possible_at_boundary["full"], "UNKNOWN")

    def test_tail_and_known_shortage_are_separate(self):
        tail = threshold(example(6, n=3, q_hi=100))
        self.assertEqual((tail["visible_lo"], tail["visible_hi"], tail["hi"]), (98, 99, 100))
        self.assertEqual((tail["status"], tail["reason"], tail["full"]), ("UNKNOWN", "UNKNOWN_TAIL", "UNKNOWN"))
        self.assertIsNone(tail["certain_cents"])
        closed = threshold(example(6, n=3))
        self.assertEqual((closed["status"], closed["reason"], closed["full"]),
                         ("PASS", "INSUFFICIENT_QUANTITY", "FAIL"))
        self.assertIsNone(closed["possible_cents"])
        all_at_p0 = example(0, q0=100, n=0)
        first = threshold(all_at_p0)
        self.assertEqual((first["possible_cents"], first["certain_cents"], first["full"]),
                         (all_at_p0["p0"], all_at_p0["p0"], "PASS"))

    def test_bounds_match_exhaustive_small_synthetic_distributions(self):
        grouped = defaultdict(list)
        for u in combinations_with_replacement(range(1, 6), 4):
            grouped[sum(u)].append(u)
        for total, layouts in grouped.items():
            r = threshold(example(total))
            counts = [96 + sum(v <= 2 for v in u) for u in layouts]
            maxima = [u[-1] for u in layouts]
            self.assertEqual((r["visible_lo"], r["visible_hi"]), (min(counts), max(counts)))
            self.assertEqual((r["possible_cents"], r["certain_cents"]),
                             (10004 + min(maxima), 10004 + max(maxima)))

    def test_one_price_for_three_delays_uses_worst_requirement(self):
        rows = [example(total, delay=delay) for total, delay in ((4, 0), (7, 100), (10, 1000))]
        task = _task([(c, threshold(c)) for c in rows])
        self.assertEqual((task["certain_cents"], task["certain_binding_delay_ms"]), (10009, 1000))
        self.assertEqual((task["possible_cents"], task["possible_binding_delay_ms"]), (10007, 1000))
        self.assertEqual(task["full"], "FAIL")

    def test_missing_and_contradictory_ticks(self):
        c = example(10)
        incomplete = {k: v for k, v in c.items() if k != "ticks"}
        self.assertEqual(threshold(incomplete)["status"], "UNKNOWN")
        with self.assertRaisesRegex(ValueError, "^STOP$"):
            threshold({**c, "ticks": 9})


if __name__ == "__main__":
    unittest.main()
