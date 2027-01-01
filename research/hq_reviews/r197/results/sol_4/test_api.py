from dataclasses import replace
from fractions import Fraction
from math import ceil
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r197 import feed
from r197.results.sol_4 import api


def annual(year, b, h):
    return feed.Outcome(
        1, f"{year - 1}-12-31", f"{year}-12-31", 12,
        {"B": Fraction(b), "H": Fraction(h)},
    )


def cents(supplement):
    return ceil(100 * Fraction(supplement))


class SensitivityTest(unittest.TestCase):
    def test_calendar_exclusion_resorts_both_accounts(self):
        rows = (annual(1997, 9, 1), annual(1998, 1, 9), annual(1999, 5, 5))
        result = api.sensitivity(rows, "B", "H")
        self.assertEqual(result["baseline"], "0")
        self.assertTrue(result["baseline_detail"]["equal"])
        self.assertEqual(result["changed"], [1997])
        first = result["years"]["1997"]
        self.assertEqual((first["n"], first["supplement"], first["k"]), (2, "4", 1))
        second = result["years"]["1998"]
        self.assertEqual(second["supplement"], "0")
        self.assertFalse(second["equal"])

    def test_choose_limiting_prefix_before_clipping(self):
        result = api.sensitivity((annual(1997, 6, 1), annual(1998, 5, 5)), "B", "H")
        self.assertEqual(result["baseline"], "0")
        self.assertEqual(result["baseline_detail"]["k"], 2)

    def test_empty_missing_and_contradictory_inputs(self):
        row = annual(1997, 2, 1)
        result = api.sensitivity((row,), "B", "H")
        removed = result["years"]["1997"]
        self.assertEqual((removed["status"], removed["n"], removed["supplement"]), ("UNKNOWN", 0, None))
        self.assertEqual(result["changed"], [])
        self.assertEqual(api.sensitivity((replace(row, value={}),), "B", "H")["status"], "UNKNOWN")
        with self.assertRaisesRegex(ValueError, "^STOP$"):
            api.sensitivity((annual(1997, -1, 2),), "B", "H")
        with self.assertRaisesRegex(ValueError, "^STOP$"):
            inconsistent = replace(annual(1998, 1, 2), start="1997-12-30")
            api.sensitivity((row, inconsistent), "B", "H")

    def test_published_input_main_pair_and_longer_horizons(self):
        result = api.study()
        cases = result["cases"]
        self.assertEqual(len(cases), 36)
        primary = cases["B-H/1"]
        self.assertEqual((cents(primary["baseline"]), primary["baseline_detail"]["k"]), (592058, 4))
        self.assertEqual(primary["changed"], [])
        self.assertEqual(primary["extremes"]["low_years"], [1998])
        self.assertEqual(primary["extremes"]["high_years"], [2008])
        maximum = primary["years"]["2008"]
        self.assertEqual((maximum["n"], cents(maximum["supplement"]), maximum["k"]), (21, 1018078, 1))
        self.assertEqual(cases["H-B/1"]["changed"], [2008])
        self.assertEqual(cases["H-B/1"]["years"]["2008"]["supplement"], "0")
        summary = result["summary"]
        example = summary["remove_one_start_example"]
        all_windows = example["all_overlapping"]
        one_start = example["only_one_start"]
        self.assertEqual((all_windows["n"], cents(all_windows["supplement"])), (13, 616773))
        self.assertEqual((one_start["n"], one_start["supplement"]), (17, "0"))
        self.assertEqual(
            summary["order_changes"]["B-H/10"]["strict_reversals"],
            [1999, 2000, 2005, 2006],
        )
        self.assertEqual(cases["B-H/10"]["years"]["2006"]["n"], 3)
