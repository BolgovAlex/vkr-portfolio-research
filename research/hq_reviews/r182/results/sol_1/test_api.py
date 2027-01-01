from dataclasses import replace
from decimal import Decimal as D
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r182 import feed
from r182.results.sol_1.api import phases, study


def example():
    def scope(name, n, assigned, nominal, pct):
        counts = {
            "targets": 2 * n, "missing": 0, "zero": 0, "positive": 2 * n,
            "transferred": n, "transfer_unknown": n, "censored": 0,
        }
        return feed.Scope(
            name, n, counts, {"nominal_of_all_target_budget": D(pct)},
            {"assigned": D(assigned), "nominal": D(nominal)},
        )

    return feed.Book(
        "H",
        dict(C=D(16), U=D(20), P=D(64), Z=D(0), R=D(0)),
        {
            "ALL": scope("ALL", 2, 5000, 1800, 36),
            "STRICT": scope("STRICT", 1, 6000, 600, 10),
            "FLAT": scope("FLAT", 1, 4000, 3000, 75),
        },
    )


class TestPhases(unittest.TestCase):
    def test_capacity_binds_and_changes_other_bound(self):
        r = phases(example())
        strict, flat = r["STRICT"], r["FLAT"]
        self.assertEqual(D(strict["c_low_pct"]), 0)
        self.assertLessEqual(D(strict["weight_low_pct"]), 60)
        self.assertGreaterEqual(D(strict["weight_high_pct"]), 60)
        self.assertLessEqual(D(strict["u_bounds_pct_of_all"][1]), D("6.0001"))
        self.assertGreaterEqual(D(flat["u_bounds_pct_of_all"][0]), D("13.9999"))
        self.assertLessEqual(D(flat["c_low_pct"]), 25)
        self.assertGreaterEqual(D(flat["c_high_pct"]), 40)
        self.assertLess(D(flat["c_high_pct"]), D("40.001"))
        self.assertEqual(strict["versus_other"], "LOWER")

    def test_incompatible_aggregate_and_structural_zero(self):
        book = example()
        total = book.scopes["ALL"]
        strict = book.scopes["STRICT"]
        total = replace(total, counts=dict(total.counts, transfer_unknown=1, transferred=3))
        strict = replace(strict, counts=dict(strict.counts, transfer_unknown=0, transferred=2))
        book = replace(book, scopes=dict(book.scopes, ALL=total, STRICT=strict))
        with_zero = phases(book)
        self.assertEqual(with_zero["STRICT"]["u_bounds_pct_of_all"], ["0.000000", "0.000000"])
        self.assertLessEqual(D(with_zero["STRICT"]["c_low_pct"]), 10)
        self.assertGreaterEqual(D(with_zero["STRICT"]["c_high_pct"]), 10)
        with self.assertRaises(ValueError):
            phases(replace(book, parts=dict(book.parts, C=D(5), U=D(31))))

    def test_published_comparisons_and_denominators(self):
        r = study()["books"]
        self.assertEqual(list(r), list(feed.BOOKS))
        for book in r.values():
            self.assertEqual((book["STRICT"]["n"], book["FLAT"]["n"]), (108, 29))
        self.assertEqual([r[k]["STRICT"]["versus_all"] for k in "HBM"], ["LOWER"] * 3)
        self.assertEqual([r[k]["FLAT"]["versus_other"] for k in "HBM"], ["HIGHER"] * 3)
        self.assertEqual(r["E"]["STRICT"]["versus_other"], "UNKNOWN")
        self.assertEqual(r["E"]["STRICT"]["versus_all"], "UNKNOWN")
        self.assertEqual(r["B"]["STRICT"]["c_high_pct"], "82.652962")
        self.assertEqual(r["B"]["FLAT"]["c_low_pct"], "83.069646")
