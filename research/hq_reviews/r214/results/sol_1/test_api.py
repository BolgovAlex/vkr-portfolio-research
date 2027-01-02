"""Авторские проверки радиуса, свидетеля и касания"""

from decimal import Decimal as D
from fractions import Fraction as F
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r214 import feed
from r214.results.sol_1.api import robustness


def _example(gaps):
    return dict(nodes={
        str(q): dict(H_bp=str(10 + gaps[q]), B_bp="20", MID_bp="10")
        for q in feed.QUANTILES
    })


class TestRobustness(unittest.TestCase):
    def test_strict_binding_radius_and_witness(self):
        c = next(c for c in feed.cases() if c["id"] == "STRICT/EQUAL")
        result = robustness(c)["comparators"]["B"]
        gaps = {q: F(row["B_bp"]) - F(row["MID_bp"]) for q, row in c["nodes"].items()}
        for symmetric, solution, expected in (
            (False, result, D(".509785")),
            (True, result["symmetric"], D(".611278")),
        ):
            self.assertEqual(D(solution["radius"]).quantize(D(".000001")), expected)
            self.assertEqual(solution["active_levels"]["receiver"], [50])
            weights = {q: F(value) for q, value in solution["weights_exact"].items()}
            self.assertEqual(sum(weights.values()), 1)
            self.assertEqual(sum(gaps[q] * w for q, w in weights.items()), 0)
            tv = sum(abs(w - F(1, 9)) for w in weights.values()) / 2
            self.assertEqual(tv, F(solution["radius_exact"]))
            if symmetric:
                self.assertTrue(all(w == weights[str(100 - int(q))] for q, w in weights.items()))
            below = {q: (w + F(1, 9)) / 2 for q, w in weights.items()}
            self.assertGreater(sum(gaps[q] * w for q, w in below.items()), 0)
        fixed = result["groups"]
        self.assertEqual(D(fixed["THREE"]["gap_bp"]).quantize(D(".000001")), D("1.280979"))
        self.assertEqual(D(fixed["OTHER_SIX"]["gap_bp"]).quantize(D(".000001")), D("1.347546"))

    def test_touch_requires_taking_all_positive_mass(self):
        gaps = dict.fromkeys(feed.QUANTILES, 1)
        gaps[50] = 0
        result = robustness(_example(gaps))["comparators"]["H"]
        for solution in (result, result["symmetric"]):
            self.assertEqual(solution["radius_exact"], "8/9")
            self.assertEqual(solution["weights_exact"]["50"], "1")
            self.assertEqual(solution["gap_at_witness_bp"], "0")
        tied = robustness(_example(dict.fromkeys(feed.QUANTILES, 0)))["comparators"]["H"]
        self.assertEqual(tied["radius_exact"], "0")
        self.assertEqual(tied["active_levels"], {"donors": [], "receiver": []})

    def test_symmetric_blocks_can_remove_all_improving_directions(self):
        gaps = dict.fromkeys(feed.QUANTILES, 1)
        gaps.update({1: -1, 99: 3})
        c = _example(gaps)
        result = robustness(c)["comparators"]["H"]
        self.assertEqual(result["radius_exact"], "7/18")
        symmetric = result["symmetric"]
        self.assertEqual(symmetric["status"], "NONE")
        self.assertEqual(symmetric["reason"], "STRICTLY_POSITIVE_MINIMUM_GAP")
        self.assertIsNone(symmetric["radius"])
        self.assertIsNone(symmetric["weights_exact"])

        del c["nodes"]["1"]["B_bp"]
        partial = robustness(c)
        self.assertEqual(partial["status"], "UNKNOWN")
        self.assertEqual(partial["comparators"]["H"]["radius_exact"], "7/18")
        self.assertEqual(partial["comparators"]["B"]["status"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
