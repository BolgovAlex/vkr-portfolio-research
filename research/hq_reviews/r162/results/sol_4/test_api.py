from itertools import combinations
from math import exp, fsum
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r162 import feed
from r162.results.sol_4.api import _scenarios, _windows
from r162.results.sol_4.publish import (
    Estimate, _atoms_supported, _cost_series, _safe_difference, _sign, _triangles_safe,
)


def row(delta):
    def book(z):
        return {
            "G": 1.0,
            "points": {(3, 0): {"A": 1.0, "z": 0.0}, (3, 10): {"A": exp(z), "z": z}},
        }
    return {"books": {"H": book(min(delta, 0)), "M": book(min(-delta, 0))}}


class ConcentrationTests(unittest.TestCase):
    def test_exact_limits_match_enumeration_and_block_may_end_at_last_month(self):
        rows = tuple(row(x) for x in (-0.010, 0.005, 0.006, -0.004, -0.009, -0.008))
        scenarios = _scenarios(rows, "HM", 3, 10, k=2)
        gaps = [feed.gap(rows, "HM", 3, 10, dates) for dates in combinations(range(len(rows)), 2)]
        exact_low = scenarios["exact_low"][1]
        exact_high = scenarios["exact_high"][1]
        self.assertAlmostEqual(feed.gap(rows, "HM", 3, 10, exact_low), min(gaps), places=14)
        self.assertAlmostEqual(feed.gap(rows, "HM", 3, 10, exact_high), max(gaps), places=14)
        self.assertEqual(scenarios["block_low"][1], (4, 5))
        self.assertEqual(scenarios["block_high"][1], (1, 2))

    def test_ties_include_exact_boundary(self):
        self.assertEqual(_windows((0.0,) * 4, 2), ((0, 1), (0, 1)))
        self.assertEqual(_sign(feed.TIE), 0)
        self.assertEqual(_sign(-feed.TIE), 0)
        self.assertEqual(_sign(2 * feed.TIE), 1)
        self.assertEqual(_sign(-2 * feed.TIE), -1)

    def test_costs_use_each_months_own_opening_capital(self):
        point = dict(A=0.998, fee=0.001, slip=0.001, buys=0.4, sells=0.6)
        rows = tuple(
            {"books": {"H": {"G": 2.0, "points": {(3, 10): point}}}} for _ in range(2)
        )
        costs = _cost_series(rows, "H", 3, 10, (0, 1))
        self.assertEqual(costs["fee"], (100.0, 199.6))
        self.assertAlmostEqual(10_000 * fsum(costs["slip"]) / fsum(costs["turnover"]), 10)

    def test_known_complement_and_nearby_differences_are_checked(self):
        values = (0.001,) * 11
        first = set(range(5))
        second = set(range(4, 11))
        self.assertTrue(_atoms_supported(values, (first,)))
        self.assertFalse(_atoms_supported(values, (first, second)))
        # Малое пересечение само по себе из сумм двух календарей не выделяется
        a, b = set(range(5)) | {15}, set(range(5, 10)) | {15}
        self.assertTrue(_atoms_supported((0.001,) * 16, (a, b)))
        self.assertFalse(_safe_difference(values, (0.001,) * 10 + (0.002,)))
        self.assertTrue(_safe_difference(values, values))


    def test_triangle_can_reveal_a_single_month(self):
        hb = (0.001,) * 10
        bm = (0.002,) * 10
        hm = tuple(a + b for a, b in zip(hb, bm, strict=True))
        mixed = (hm[0] + 0.0001, *hm[1:])
        anchors = {
            "HB": [Estimate(hb, hb, (3, 10, (1,)))],
            "BM": [Estimate(bm, bm, (3, 10, (2,)))],
        }
        candidate = Estimate(mixed, mixed, (3, 10, (3,)))
        self.assertFalse(_triangles_safe(candidate, "HM", anchors))


if __name__ == "__main__":
    unittest.main()
