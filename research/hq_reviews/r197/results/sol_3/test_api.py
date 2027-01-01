"""Авторские проверки смены знака, плато и точной частоты недобора"""

from decimal import Decimal as D
from fractions import Fraction as F
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r197 import feed
from r197.results.sol_3.api import deficits, study


def _group(xs, ys):
    return tuple(
        feed.Outcome(1, f"{2000+i}-12-31", f"{2001+i}-12-31", 12, {"B": F(x), "H": F(y)})
        for i, (x, y) in enumerate(zip(xs, ys, strict=True))
    )


def _rounded(value):
    exact = F(value)
    return (D(exact.numerator) / D(exact.denominator)).quantize(D("0.00000001"))


class DeficitTests(unittest.TestCase):
    def test_primary_published_threshold_and_frequency_depth(self):
        primary = next((g for key, g, a, b in feed.cases() if key == "B-H/1"))
        row = deficits(primary, "B", "H")
        self.assertEqual((row["n"], row["paired_equal"]), (22, 4))
        self.assertEqual(_rounded(row["min_delta"]), D("-1346.78066459"))
        self.assertEqual(_rounded(row["max_delta"]), D("98.20780787"))
        switch, = row["switches"]
        z = F(switch["low"])
        self.assertEqual((switch["from_sign"], switch["to_sign"]), (1, -1))
        self.assertEqual(_rounded(switch["low"]), D("87860.68115624"))
        x, y = ([g.value[book] for g in primary] for book in ("B", "H"))
        delta = sum(max(F(0), z - v) for v in y) - sum(max(F(0), z - v) for v in x)
        self.assertEqual(delta, 0)
        self.assertNotIn(z, x + y)

        principal = row["target_profiles"]["100000"]
        self.assertEqual((principal["left"]["below"], principal["right"]["below"]), (5, 5))
        self.assertEqual((principal["left"]["equal"], principal["right"]["equal"]), (4, 4))
        self.assertEqual(principal["frequency_effect_usd"], "0")
        self.assertEqual(principal["depth_effect_usd"], row["at_targets"]["100000"])
        quarter = row["target_profiles"]["75000"]
        self.assertEqual(quarter["left"]["mean_usd"], "0")
        self.assertIsNone(quarter["left"]["depth_usd"])
        self.assertIsNone(quarter["right"]["depth_usd"])
        self.assertEqual(row["mean_conflict"]["preferred_by_deficit"], "B")
        self.assertEqual(row["mean_conflict"]["anchors"],
                         [{"book": "B", "start": "2007-12-31", "end": "2008-12-31"}])

    def test_interior_crossing_extremum_plateau_and_reverse_direction(self):
        g = _group([2, 10], [4, 6])
        row = deficits(g, "B", "H")
        self.assertEqual((row["min_delta"], row["min_at"], row["max_delta"], row["max_at"]),
                         ("-1", "4", "1", "10"))
        self.assertEqual(row["switches"], [{"low": "8", "high": "8", "from_sign": -1, "to_sign": 1}])
        self.assertEqual(row["intervals"], [
            {"low": "0", "high": "2", "low_inclusive": True, "high_inclusive": True, "sign": 0},
            {"low": "2", "high": "8", "low_inclusive": False, "high_inclusive": False, "sign": -1},
            {"low": "8", "high": "8", "low_inclusive": True, "high_inclusive": True, "sign": 0},
            {"low": "8", "high": None, "low_inclusive": False, "high_inclusive": False, "sign": 1},
        ])
        reverse = deficits(g, "H", "B")
        self.assertEqual([x["sign"] for x in reverse["intervals"]], [0, 1, 0, -1])
        self.assertEqual((reverse["min_at"], reverse["max_at"]), ("10", "4"))

    def test_zero_plateau_duplicate_outcomes_and_equal_distributions(self):
        row = deficits(_group([1, 3, 4, 7], [2, 2, 4, 6]), "B", "H")
        self.assertEqual(row["slope_events"], [["1", -1], ["2", 2], ["3", -1], ["6", 1], ["7", -1]])
        self.assertEqual(row["switches"], [{"low": "3", "high": "6", "from_sign": -1, "to_sign": 1}])
        identical = deficits(_group([1, 3], [3, 1]), "B", "H")
        self.assertEqual((identical["paired_equal"], identical["min_at"], identical["max_at"]), (0, "0", "0"))
        self.assertEqual(identical["slope_events"], [])
        self.assertEqual(identical["intervals"], [
            {"low": "0", "high": None, "low_inclusive": True, "high_inclusive": False, "sign": 0},
        ])

    def test_all_directions_empty_group_and_bad_capital(self):
        summary = study()
        self.assertEqual(len(summary["cases"]), 36)
        self.assertEqual([r["both_signs"] for r in summary["summary"]["by_horizon"].values()], [8, 4, 6])
        self.assertEqual(summary["summary"]["strongest_mean_conflict"]["key"], "B-M/10")
        empty = deficits((), "B", "H")
        self.assertEqual(empty["status"], "UNKNOWN")
        self.assertIsNone(empty["min_delta"])
        with self.assertRaisesRegex(ValueError, "^STOP capital"):
            deficits(_group([0], [1]), "B", "H")


if __name__ == "__main__":
    unittest.main()
