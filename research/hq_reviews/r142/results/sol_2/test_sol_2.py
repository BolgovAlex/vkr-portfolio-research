"""Учебные проверки границ удалений, равенств и перекрытий"""

import sys
import unittest
from math import prod
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r142 import feed
from r142.results.sol_2 import study
from r142.results.sol_2.api import deletions, dependence, overlap, survivors


class Sol2Tests(unittest.TestCase):
    def test_removal_at_both_ends_and_in_the_middle(self):
        self.assertEqual(list(survivors(25, 0)), list(range(12, 25)))
        self.assertEqual(list(survivors(25, 24)), list(range(13)))
        self.assertEqual(list(survivors(25, 12)), [0, 24])
        self.assertNotIn(0, survivors(25, 11))
        self.assertIn(0, survivors(25, 12))

    def test_recomputing_each_tail_changes_direction_without_stitching(self):
        x = (0.8, *([0.05] * 24))
        y = (0.2,) * 25
        w = (1.0, *([0.0] * 24))
        stats = dependence(dict(x=x, y=y, w=w))
        self.assertEqual(stats, dict(negative=12, zero=0, positive=13, covered=12, disjoint=1))
        _, sizes, unknown = deletions(x, y)
        self.assertEqual(sizes[13], 2)
        self.assertEqual(sizes[2], 3)
        self.assertEqual(unknown, 0)

    def test_exactly_one_shared_month_is_still_overlap(self):
        two_windows = (0.5, *([0.0] * 10), 0.5)
        counts, disjoint = overlap(two_windows)
        self.assertEqual((len(counts), max(counts), disjoint), (23, 2, 1))
        self.assertEqual(counts[11], 2)
        counts, disjoint = overlap((0.5, *([0.0] * 11), 0.5))
        self.assertEqual((len(counts), max(counts), disjoint), (24, 1, 2))

    def test_equal_and_unavailable_are_distinct(self):
        self.assertEqual(deletions((0.05,) * 25, (0.05,) * 25)[0]["zero"], 25)
        signs, sizes, unknown = deletions((0.05,) * 8, (0.05,) * 8)
        self.assertEqual(sum(signs.values()), 0)
        self.assertEqual(sizes[0], unknown)
        self.assertEqual(unknown, 8)

    def test_window_permutation_and_missing_month_weight_fail(self):
        g = (0.95, 1.02, *([1.0] * 34))
        losses = tuple(1 - prod(g[i:i + 12]) for i in range(25))
        w = (1.0, *([0.0] * 24))
        coverage, _ = overlap(w)
        k = tuple(float(v > 0) for v in coverage)
        wx = feed.tail(losses)[1]
        case = dict(x=losses, y=losses, w=w, wx=wx, wy=wx, k=k,
                    months=tuple(dict(gx=x, gy=x) for x in g))
        self.assertEqual(study.validate_case(case, coverage, 36), "zero")
        with self.assertRaisesRegex(study.Invalid, "^WINDOW_ALIGNMENT$"):
            study.validate_case(dict(case, x=losses[::-1]), coverage, 36)
        with self.assertRaisesRegex(study.Invalid, "^MONTH_SUPPORT$"):
            study.validate_case(dict(case, k=(0.0, *k[1:])), coverage, 36)


if __name__ == "__main__":
    unittest.main()
