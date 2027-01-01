"""Авторские проверки граней, точного порога и состава остатка"""

from dataclasses import replace
from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r180 import feed
from r180.results.sol_3.api import _cut, _square, region, study


class RegionTests(unittest.TestCase):
    def test_exact_bounds_and_original_nav_from_the_archive(self):
        cases = study()["cases"]
        expected = (
            ("H-M1", "-51.177220", "8.053490", [1, 0, 0], [0, 0, 0]),
            ("H-M3", "-80673.467350", "9703.701140", [0, 0, 1], [1, 1, 0]),
            ("H-M10", "-88658.355730", "10351.912760", [0, 0, 1], [1, 1, 0]),
        )
        for p, case, target in zip(feed.cases(), cases, expected, strict=True):
            with self.subTest(pair=case["pair"]):
                r = case["result"]
                self.assertEqual(
                    (case["pair"], r["minimum_usd"], r["maximum_usd"],
                     r["minimum_vertex"], r["maximum_vertex"]), target,
                )
                self.assertEqual(len(r["vertices"]), 8)
                full = r["vertices"][-1]
                self.assertEqual(full["weights"], [1, 1, 1])
                self.assertEqual(Q(full["h_usd"]), p.h.end.nav)
                self.assertEqual(Q(full["m_usd"]), p.m.end.nav)
                self.assertEqual(Q(r["full_usd"]), p.h.end.nav - p.m.end.nav)
                self.assertEqual(Q(r["cash_usd"]), p.h.end.cash - p.m.end.cash)

        m3 = cases[1]["result"]
        self.assertEqual(m3["cuts"]["diagonal"]["root"], [1078480105, 1143106407])
        m10 = cases[2]["result"]
        self.assertEqual(m10["isrg_shares"], {"H": 0, "M10": 24})
        self.assertEqual(m10["cuts"]["diagonal"]["kind"], "NONE")
        self.assertEqual(m10["cuts"]["c"]["root"], [36971117, 49332000])
        self.assertEqual(m10["square"]["equality"]["points"][-1],
                         [[1, 1], [36971117, 49332000]])

    def test_constant_cut_and_ties_at_closed_boundaries(self):
        flat = _cut(Q(0), Q(0))
        self.assertEqual((flat["kind"], flat["root"], flat["strict"]), ("ALL", None, {"H": None, "M": None}))
        self.assertEqual(_cut(Q(1), Q(0))["kind"], "NONE")
        at_zero = _cut(Q(0), Q(1))
        self.assertEqual(at_zero["root"], [0, 1])
        self.assertIsNone(at_zero["strict"]["M"])
        self.assertFalse(at_zero["strict"]["H"]["lower_closed"])
        at_one = _cut(Q(-1), Q(1))
        self.assertEqual(at_one["root"], [1, 1])
        self.assertIsNone(at_one["strict"]["H"])
        self.assertFalse(at_one["strict"]["M"]["upper_closed"])

    def test_square_corner_edge_and_identity(self):
        corner = _square(Q(-2), Q(1), Q(1))
        self.assertEqual(corner["equality"]["kind"], "POINT")
        self.assertEqual(corner["equality"]["points"], [[[1, 1], [1, 1]]])
        self.assertEqual(corner["strict_possible"], {"H": False, "M": True})
        edge = _square(Q(-1), Q(1), Q(0))
        self.assertEqual(edge["equality"]["kind"], "SEGMENT")
        self.assertEqual(edge["equality"]["points"], [[[1, 1], [0, 1]], [[1, 1], [1, 1]]])
        self.assertEqual(_square(Q(0), Q(0), Q(0))["equality"]["kind"], "ALL")

    def test_unverified_terminal_holdings_leave_dependent_thresholds_unknown(self):
        pair = feed.pair("M3")
        signal = max(pair.m.decisions)
        original = pair.m.decisions[signal]
        amended = dict(original["after_trade"], positions={"OTHER": "1"})
        decisions = dict(pair.m.decisions)
        decisions[signal] = dict(original, after_trade=amended)
        result = region(replace(pair, m=replace(pair.m, decisions=decisions)))
        self.assertEqual((result["status"], result["reason"]), ("UNKNOWN", "OTHER_TERMINAL_POSITIONS"))
        self.assertIsNone(result["minimum_usd"])
        self.assertIsNone(result["square"])
        self.assertTrue(all(cut is None for cut in result["cuts"].values()))
        self.assertEqual(result["full_usd"], "4523.841140")


if __name__ == "__main__":
    unittest.main()
