"""Независимые проверки границ при свободных знаках и общих интервалах"""

import sys
import unittest
from collections import Counter
from fractions import Fraction
from itertools import product
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r128.results.astra.measures import Sample, describe
from r128.results.astra.joint import joint_repair


class Bounds(unittest.TestCase):
    def test_strict_half_and_empty_set(self):
        for s in (Sample(1, 0, 0, 1, 0), Sample(0, 1, 0, 0, 1)):
            self.assertEqual(s.status, "UNKNOWN")
        self.assertEqual(Sample(1, 1, 0, 0, 0).status, "EQUAL")
        self.assertEqual(Sample(0, 1, 0, 0, 0).status, "BELOW")
        empty = Sample(0, 0, 0, 0, 0)
        self.assertIsNone(empty.record()["lower"])
        self.assertEqual(empty.status, "UNKNOWN")

    def test_small_completions_include_conflicts(self):
        for p, z, neg, gap, disputed in product(range(3), repeat=5):
            s = Sample(p, z, neg, gap, disputed)
            if not s.n:
                continue
            possible = [Fraction(p + sum(y), s.n)
                        for y in product((0, 1), repeat=gap + disputed)]
            row = s.record()
            self.assertEqual(row["lower"], str(min(possible)))
            self.assertEqual(row["upper"], str(max(possible)))
            self.assertEqual(s.status == "ABOVE", all(x > Fraction(1, 2) for x in possible))
            self.assertEqual(s.status == "BELOW", all(x < Fraction(1, 2) for x in possible))
            for k in range(gap+1):
                repair = s.repair(k)
                self.assertEqual(bool(repair["above_possible"]), (p+k)/s.n > 0.5)
                self.assertEqual(bool(repair["below_possible"]), (p+gap+disputed-k)/s.n < 0.5)
        with self.assertRaises(ValueError):
            Sample(0, 0, 0, 0, 1).repair(1)

    def test_three_lost_tickers_can_create_false_certainty(self):
        counts = Counter({("consensus", "full_id", False, "positive"): 2934,
                          ("consensus", "full_id", False, "zero"): 31,
                          ("consensus", "full_id", False, "negative"): 2944,
                          ("consensus", "full_id", False, "missing"): 40,
                          ("consensus", "full_id", True, "missing"): 3})
        row = describe(counts, "consensus", "full_id")
        self.assertEqual((row["status"], row["stay_status"]), ("UNKNOWN", "BELOW"))
        self.assertEqual((row["upper"], row["stay_upper"]), ("2977/5952", "2974/5949"))
        self.assertEqual((row["strict_gained"], row["reversed"]), (1, 0))

    def test_same_missing_keys_in_adjacent_windows(self):
        # В двух соседних окнах ровно один общий пропуск на старте 29
        def row(**fields):
            return dict(series="consensus", screen="full_id", **fields)

        months = [row(start=i, end=i+1, priority=1, missing=int(i in (0, 29)))
                  for i in range(61)]
        windows = [row(start=0, end=60, asof=61, status="UNKNOWN", positive=3, negative=2,
                       zero=0, missing=2, conflict=0),
                   row(start=1, end=61, asof=62, status="UNKNOWN", positive=2, negative=3,
                       zero=0, missing=1, conflict=0)]
        limits = [row(asof=61, status="UNKNOWN", priority_available=2, available=2,
                      priority_above_possible=1, priority_below_possible=1),
                  row(asof=62, status="UNKNOWN", priority_available=1, available=1,
                      priority_above_possible=0, priority_below_possible=1)]
        rows, proof = joint_repair(dict(months=months, windows=windows, recovery=limits))
        self.assertEqual([x["priority_down"] for x in rows], [1, 1])
        self.assertEqual([x["priority_witness"] for x in rows], ["ABOVE", "BELOW"])
        self.assertEqual(proof["priority_nonpositive"], 1)
        self.assertEqual(proof["priority_strict"], 2)


if __name__ == "__main__":
    unittest.main()
