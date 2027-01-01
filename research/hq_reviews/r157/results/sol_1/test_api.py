from fractions import Fraction as Q
from math import lcm
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from api import limits
from r157 import feed


def decision(caps, endpoints):
    """Собрать строку из заданных потолков и вымышленных конечных множителей"""
    den = lcm(*(value.denominator for value in endpoints))
    diff = tuple(int((value - 1) * den) for value in endpoints)
    lo, _ = feed.sizing.optimum(diff, den)
    cap_r, cap_s, cap_d = caps
    row = {
        "den": den, "diff": diff,
        "cap_r": cap_r, "cap_s": cap_s, "cap_d": cap_d,
        "z_r": min(lo, cap_r), "z_s": min(lo, cap_s), "z_d": min(lo, cap_d),
    }
    row["cut_s"] = feed.smaller(row, cap_r, cap_s)
    row["peak"] = feed.smaller(row, cap_s, cap_d)
    row["cut_d"] = feed.smaller(row, cap_r, cap_d)
    return row


def decision_from_paths(*paths):
    scores = zip(*(feed.stresses(path) for path in paths), strict=True)
    # Каждый из одного или двух сценариев имеет вероятность выше 5%
    caps = tuple(min(Q(1), Q(1) / highest) if highest > 1 else Q(1)
                 for highest in map(max, scores))
    return decision(caps, tuple(path[-1] for path in paths))


class LimitsTests(unittest.TestCase):
    def test_stage_overlap_and_unchanged_stake(self):
        peak_only = decision_from_paths((1, 2, 1, Q(6, 5)))
        start_only = decision_from_paths((1, Q(1, 2), Q(6, 5)))
        both = decision_from_paths((1, 2, Q(1, 2), Q(6, 5)))
        flat = decision_from_paths((1, 2, 1))

        self.assertEqual((peak_only["z_r"], peak_only["z_s"], peak_only["z_d"]), (1, 1, Q(1, 3)))
        self.assertEqual((both["z_r"], both["z_s"], both["z_d"]), (1, Q(1, 2), Q(1, 5)))
        self.assertEqual(flat["z_r"], 0)
        self.assertEqual(flat["cap_d"], Q(1, 3))
        self.assertEqual(limits([peak_only, start_only, both, flat]), {
            "lower_cap": 4, "cut": 3, "start": 2, "peak": 2, "both": 1, "peak_only": 1,
            "pp1": 3, "pp5": 3, "pp10": 3,
        })

    def test_exact_touch_and_strict_violation(self):
        row = decision_from_paths((1, Q(4, 5)), (1, Q(5, 3), 1, Q(5, 4)))
        self.assertEqual(row["cap_d"], Q(1, 2))
        self.assertEqual(feed.sizing.sign_at(row["diff"], row["den"], Q(1, 2)), 0)
        self.assertEqual(limits([row])["lower_cap"], 1)
        self.assertEqual(limits([row])["cut"], 0)

        eps = Q(1, 1 << 180)
        for z, violates in ((Q(1, 3), False), (Q(1, 3) + eps, True)):
            self.assertEqual(Q(1) < Q(3, 4) * (1 + z), violates)

    def test_sizes_include_equality_without_float(self):
        steps = (Q(1, 100), Q(1, 20), Q(1, 10))
        rows = [
            decision((Q(1), Q(1), 1 - gap), (Q(6, 5),))
            for step in steps for gap in (step - Q(1, 1 << 180), step)
        ]
        counts = limits(iter(rows))
        self.assertEqual((counts["pp1"], counts["pp5"], counts["pp10"]), (5, 3, 1))
        self.assertTrue(all(type(value) is int for value in counts.values()))

    def test_inconsistent_rows_stop(self):
        row = decision_from_paths((1, 2, 1, Q(6, 5)))
        with self.assertRaisesRegex(ValueError, "Знак"):
            limits([dict(row, peak=False)])
        with self.assertRaisesRegex(ValueError, "вложенность"):
            limits([dict(row, cap_s=Q(1, 4))])
        with self.assertRaisesRegex(ValueError, "точными"):
            limits([dict(row, z_d=float(Q(1, 3)))])
