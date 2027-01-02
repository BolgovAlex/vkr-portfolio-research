from copy import deepcopy
from decimal import Decimal as D
import unittest

from api import DELTA, decision, feed, study


def example(left_nav, right_nav, low="0", high="6"):
    books = {k: dict(nav_usd="100000", turn_pct="10", dd_pct="10") for k in feed.BOOKS}
    books["B"].update(nav_usd=left_nav, turn_pct="35", dd_pct="15")
    books["M"]["nav_usd"] = right_nav
    interval = dict(status="AVAILABLE", block_months=6, interval_bp=dict(low=low, high=high))
    return dict(id="TEST", months=12, books=books, pairs={"B-M": {"direct_interval": interval}})


class DecisionTests(unittest.TestCase):
    def test_published_paths(self):
        result = study()
        bridge = result["bridge"]
        self.assertEqual(bridge["status"], "OK")
        self.assertEqual(bridge["practical_both"], ["M-B", "H-B"])
        self.assertEqual(bridge["practical_and_direct_both"], [])
        self.assertEqual(bridge["dominance_both"], ["M-B", "H-B", "E-B"])
        self.assertEqual(bridge["nondominated"], ["H", "M", "E"])
        for case in result["cases"].values():
            directions = case["directions"]
            self.assertEqual(len(directions), 12)
            self.assertEqual(
                [name for name, row in directions.items() if row["joint"]], ["M-B", "H-B"]
            )
            self.assertEqual(directions["M-B"]["direct"]["status"], "UNKNOWN")
            self.assertEqual(directions["H-B"]["direct"]["growth_rule"], "INCONCLUSIVE")
            self.assertTrue(directions["E-B"]["dominates"])
            self.assertEqual(directions["E-B"]["failed"], ["growth"])
        strict, flat = (result["cases"][name]["directions"] for name in ("STRICT", "FLAT"))
        self.assertEqual(round(D(strict["M-B"]["year_pct"]), 6), D("1.008710"))
        self.assertEqual(round(D(strict["B-M"]["shortfall_usd"]), 2), D("122598.43"))
        self.assertEqual(strict["H-M"]["direct"]["growth_rule"], "PRACTICALLY_EQUAL")
        self.assertEqual(flat["H-M"]["direct"]["growth_rule"], "INCONCLUSIVE")

    def test_inclusive_limits_and_strict_statistical_endpoints(self):
        c = example("100500", "100000")
        result = decision(c)["directions"]
        forward = result["B-M"]
        self.assertEqual(
            tuple(forward[k] for k in ("year_pct", "turn_pp", "dd_pp", "shortfall_usd")),
            ("0.50000000", "25.00000000", "5.00000000", "0.00000000"),
        )
        self.assertIs(forward["joint"], True)
        self.assertEqual(forward["direct"]["growth_rule"], "INCONCLUSIVE")
        self.assertEqual(result["M-B"]["direct"]["interval_bp"], dict(low="-6.00000000", high="0.00000000"))

        c["pairs"]["B-M"]["direct_interval"]["interval_bp"]["low"] = "0.01"
        result = decision(c)["directions"]
        self.assertEqual(result["B-M"]["direct"]["growth_rule"], "CANDIDATE_ADVANTAGE")
        self.assertEqual(result["M-B"]["direct"]["growth_rule"], "CONTROL_ADVANTAGE")

        touching = example("100000", "100000", low="-1", high=str(DELTA))
        inside = deepcopy(touching)
        inside["pairs"]["B-M"]["direct_interval"]["interval_bp"]["high"] = "1"
        for name in ("B-M", "M-B"):
            self.assertEqual(decision(touching)["directions"][name]["direct"]["growth_rule"], "INCONCLUSIVE")
            self.assertEqual(decision(inside)["directions"][name]["direct"]["growth_rule"], "PRACTICALLY_EQUAL")

    def test_reciprocal_percentage_and_missing_input(self):
        c = example("99501", "100000")
        result = decision(c)
        self.assertEqual(D(result["directions"]["B-M"]["year_pct"]), D("-0.499"))
        self.assertGreater(D(result["directions"]["M-B"]["year_pct"]), D("0.5"))
        self.assertIs(result["directions"]["B-M"]["growth_ok"], False)
        self.assertIs(result["directions"]["M-B"]["growth_ok"], True)
        self.assertIs(result["directions"]["H-E"]["dominates"], False)

        del c["books"]["M"]["nav_usd"]
        result = decision(c)
        self.assertEqual(result["status"], "UNKNOWN")
        reverse = result["directions"]["M-B"]
        self.assertIsNone(reverse["joint"])
        self.assertIsNone(reverse["shortfall_usd"])
        self.assertEqual(reverse["unknown"], ["growth"])
        self.assertEqual(reverse["direct"]["growth_rule"], "UNKNOWN")
