from dataclasses import replace
from decimal import Decimal
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve()
sys.path[:0] = [str(HERE.parents[3]), str(HERE.parent)]

import api
from r182 import feed


def _synthetic(**values):
    p = {key: Decimal(value) for key, value in values.items()}
    counts = {
        "targets": 5, "missing": 1, "zero": 1, "positive": 3,
        "transferred": 1, "transfer_unknown": 1, "censored": 1,
    }
    nominal = p["C"] + p["U"]
    pct = {
        "missing_of_all_target_budget": p["P"],
        "zero_of_all_target_budget": p["Z"],
        "rounding_of_all_target_budget": p["Z"] + p["R"],
        "nominal_of_all_target_budget": nominal,
        "commission_of_all_target_budget": nominal * feed.FEE,
    }
    scopes = {
        "ALL": feed.Scope("ALL", 2, {k: 2 * v for k, v in counts.items()}, pct, {}),
        "STRICT": feed.Scope("STRICT", 1, counts, {}, {}),
        "FLAT": feed.Scope("FLAT", 1, counts, {}, {}),
    }
    return feed.Book("H", p, scopes)


class ScaleTest(unittest.TestCase):
    def test_published_case_and_fee(self):
        r = api.scale(feed.book("H"), "100000.00")
        self.assertEqual(r["parts_usd"], {
            "C": "86776.08", "P": "10921.80", "U": "2117.82", "Z": "0.38", "R": "183.92",
        })
        self.assertEqual(r["balance_usd"], "0.00")
        self.assertEqual(r["fee_usd"], "26.67")
        self.assertEqual(r["part_bounds_usd"]["P"], {"low": "10921.80", "high": "10921.81"})
        self.assertEqual(r["price_vs_rounding"], {
            "rounding_and_zero_usd": "184.30", "gap_usd": "10737.51",
            "gap_bounds_usd": {"low": "10737.50", "high": "10737.52"}, "status": "ABOVE",
        })

    def test_one_cent_and_half_cent_keep_balance_separate(self):
        b = _synthetic(C=20, P=20, U=20, Z=20, R=20)
        r = api.scale(b, "0.01")
        self.assertEqual(set(r["parts_usd"].values()), {"0.00"})
        self.assertEqual(r["balance_usd"], "0.01")
        self.assertEqual(r["fee_usd"], "0.00")
        self.assertEqual(r["part_bounds_usd"]["P"], {"low": "0.00", "high": "0.01"})
        self.assertEqual(r["part_status"]["P"], "BELOW_DISPLAY_CENT")
        tied = api.scale(_synthetic(C=50, P=20, U=10, Z=10, R=10), "0.01")
        self.assertEqual(tied["parts_usd"]["C"], "0.01")

    def test_source_zero_and_zero_count_have_different_bounds(self):
        positive_possible = api.scale(_synthetic(C=50, P=20, U=10, Z=0, R=20), "100000")
        zero_count = api.scale(feed.book("E"), "100000")
        self.assertEqual(positive_possible["parts_usd"]["Z"], "0.00")
        self.assertEqual(zero_count["parts_usd"]["Z"], "0.00")
        self.assertEqual(positive_possible["part_status"]["Z"], "SOURCE_ZERO_POSITIVE_POSSIBLE")
        self.assertEqual(zero_count["part_status"]["Z"], "ZERO_COUNT")
        self.assertEqual(positive_possible["part_bounds_usd"]["Z"], {"low": "0.00", "high": "0.01"})
        self.assertEqual(zero_count["part_bounds_usd"]["Z"], {"low": "0.00", "high": "0.00"})
        self.assertEqual(positive_possible["price_vs_rounding"]["status"], "UNKNOWN")

    def test_mean_precision_does_not_change_display_balance(self):
        r = api.study()["books"]["M"]["mean_assignment"]
        self.assertEqual(r["budget_bounds_usd"], {"low": "220879.01", "high": "220879.03"})
        self.assertEqual(r["balance_usd"], "-0.01")
        delta = Decimal(r["budget_usd"]) - sum(Decimal(value) for value in r["parts_usd"].values())
        self.assertEqual(delta, Decimal("-0.01"))

    def test_invalid_budget_or_mismatched_balance_or_fee(self):
        b = _synthetic(C=20, P=20, U=20, Z=20, R=20)
        for value in ("0", "0.001", "-1", "1.000", "1e2", "NaN", "1,20", 20, None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                api.scale(b, value)
        with self.assertRaises(ValueError):
            api.scale(replace(b, parts={**b.parts, "C": Decimal(0)}), "100")
        scope = b.scopes["ALL"]
        invalid = replace(scope, pct={**scope.pct, "commission_of_all_target_budget": Decimal(1)})
        with self.assertRaises(ValueError):
            api.scale(replace(b, scopes={**b.scopes, "ALL": invalid}), "100")
