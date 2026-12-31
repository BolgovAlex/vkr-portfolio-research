from fractions import Fraction as Q
from itertools import permutations
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r155.results.sol_4 import api, run


def window(x, y, unit=10):
    den = unit**2

    def over(a, b):
        return Q(a * b, den) < Q(3, 4)

    return dict(
        x=x, y=y, unit=unit, den=den, t=60,
        bad_adj=sum(over(a, b) for a, b in zip(x, y, strict=True)),
        bad_ind=sum(over(a, b) for a in x for b in y),
    )


class DisjointTests(unittest.TestCase):
    def test_calendar_geometry_and_touching_blocks(self):
        allowed = api._allowed(49)
        self.assertEqual(int(allowed.sum()), 1928)
        self.assertEqual(int((~allowed).sum()), 473)
        self.assertEqual((int(allowed[0].sum()), int(allowed[11].sum())), (49, 38))
        self.assertTrue(allowed[0, 0])
        self.assertFalse(allowed[1, 0])
        self.assertFalse(allowed[11, 0])
        self.assertTrue(allowed[12, 0])

    def test_ban_changes_worst_link_and_uses_both_marginals(self):
        row = window((1, 2), (3, 2), unit=2)
        bad = api._violations(row)
        np.testing.assert_array_equal(bad, [[0, 1], [0, 0]])
        self.assertEqual(api._match(bad, np.ones_like(bad, dtype=bool), maximize=True), 1)
        self.assertEqual(api.disjoint((row,)), dict(low=(0,), high=(0,), ordered=(0,)))

    def test_small_matching_against_all_permutations_with_repeats(self):
        row = window((7, 7, 10, 8, 11), (11, 7, 10, 8, 9))
        x, y = row["x"], row["y"]
        half = 2
        n = len(x)
        totals = []
        chronological = []
        for perm in permutations(range(n)):
            positions = [
                (range(i, i + half), range(j + half, j + 2 * half))
                for i, j in enumerate(perm)
            ]
            if any(set(a) & set(b) for a, b in positions):
                continue
            hits = sum(Q(x[i] * y[j], row["den"]) < Q(3, 4) for i, j in enumerate(perm))
            totals.append(hits)
            if all(a[-1] < b[0] for a, b in positions):
                chronological.append(perm)
        self.assertEqual(chronological, [tuple(range(n))])
        self.assertGreater(len(totals), 1)
        bad, allowed = api._violations(row), api._allowed(n, half)
        self.assertEqual(api._match(bad, allowed, maximize=False), min(totals))
        self.assertEqual(api._match(bad, allowed, maximize=True), max(totals))

    def test_exact_threshold_with_large_numerators(self):
        unit = 2**200
        tie = 3 * unit // 4
        row = window((unit,) * 3, (tie - 1, tie, tie + 1), unit)
        indicator = api._violations(row)
        np.testing.assert_array_equal(indicator, [[1, 0, 0]] * 3)
        self.assertEqual(api.disjoint((row,)), dict(low=(1,), high=(1,), ordered=(1,)))

    def test_infeasible_mask_and_inconsistent_metadata_stop(self):
        row = window((1, 2), (3, 2), unit=2)
        with self.assertRaises(ValueError):
            api._match(api._violations(row), np.zeros((2, 2), dtype=bool), maximize=False)
        row["bad_adj"] = 1
        with self.assertRaises(ValueError):
            api.disjoint((row,))

    def test_threshold_classification_uses_both_denominators(self):
        row = window((1, 2), (3, 2), unit=2)
        feed = SimpleNamespace(HISTORY=60, LAST=60, PAIRS=2)
        result = run._book("H", (row,), feed, api)
        self.assertEqual(result["disjoint_all_pass"], 1)
        self.assertEqual(result["ordered_pass"], 1)
        self.assertEqual(result["independent_pass"], 0)
        self.assertEqual(result["independent_fail_all_pass"], 1)


if __name__ == "__main__":
    unittest.main()
