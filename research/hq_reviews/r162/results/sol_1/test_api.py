from itertools import combinations
from math import exp, fsum
import unittest

from api import _pair_edges, feed
from run import _decision, _protected


def history(left, right, base=0.01):
    return tuple(
        {"books": {
            "H": {"G": exp(base / len(left)), "points": {(3, 0): {"A": 1.0}, (3, 10): {"A": exp(a), "z": a}}},
            "M": {"G": 1.0, "points": {(3, 0): {"A": 1.0}, (3, 10): {"A": exp(b), "z": b}}},
        }}
        for a, b in zip(left, right, strict=True)
    )


class BoundTests(unittest.TestCase):
    def test_extrema_match_enumeration_with_optional_budget(self):
        rows = history((-0.013, -0.02, -0.003, -0.008), (-0.009, -0.02, -0.01, -0.003))
        edges = _pair_edges(rows, "HM", 3, 10, 2)
        sets = [d for k in range(3) for d in combinations(range(len(rows)), k)]
        common = [feed.gap(rows, "HM", 3, 10, d) for d in sets]
        independent = [
            fsum(feed.logs(rows, "H", 3, 10, a)) - fsum(feed.logs(rows, "M", 3, 10, b))
            for a in sets for b in sets
        ]
        for key, want in (("low", min(common)), ("high", max(common)),
                          ("independent_low", min(independent)), ("independent_high", max(independent))):
            self.assertAlmostEqual(edges[key].value, want)
        self.assertEqual(edges["high"].left_dates, (2,))
        self.assertEqual(edges["low"].left_dates, (0, 3))

    def test_shared_cost_cancels_but_separate_can_reverse(self):
        rows = history((-0.03, -0.03), (-0.03, -0.03))
        edges = _pair_edges(rows, "HM", 3, 10, 1)
        self.assertEqual(edges["low"].left_dates, ())
        self.assertEqual(edges["high"].right_dates, ())
        self.assertEqual(edges["independent_low"].left_dates, (0,))
        self.assertEqual(edges["independent_low"].right_dates, ())
        self.assertAlmostEqual(edges["low"].value, 0.01)
        self.assertAlmostEqual(edges["high"].value, 0.01)
        self.assertAlmostEqual(edges["independent_low"].value, -0.02)
        self.assertAlmostEqual(edges["independent_high"].value, 0.04)

    def test_tie_band_and_inclusive_growth_threshold(self):
        result = _decision(-feed.TIE, 270 * feed.DELTA, 270)
        self.assertEqual(result["signs"], [0, 1])
        self.assertEqual(result["delta_forward"], "some")
        self.assertEqual(result["delta_reverse"], "none")

    def test_release_hides_recoverable_rare_contrast(self):
        public = (0.02,) * 8
        rare = (0.03,) * 4 + (0.02,) * 4
        safe = (0.03,) * 5 + (0.02,) * 3
        self.assertEqual(_protected({"left": (public,), "right": (rare,)}, ()), {"left", "right"})
        self.assertEqual(_protected({"left": (rare,), "right": (safe,)}, (public,)), {"left"})
        self.assertEqual(_protected({"same": (public,), "zero": ((0.0,) * 8,)}, (public,)), set())
