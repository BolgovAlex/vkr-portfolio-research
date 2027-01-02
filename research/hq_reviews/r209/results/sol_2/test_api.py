from fractions import Fraction
from itertools import product
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import render, stress


def group(price, d, qty, limits):
    return {
        "date": "2020-06-11", "security": "TEST", "phase": "MODEL",
        "p": price, "d": d, "qty": qty, "limits": limits,
        "cap": min(d * (limit - price) for limit in limits.values()),
    }


def case(delta=200000):
    return {
        "id": "B-H/ALL", "pair": "B-H", "window": "ALL", "left": "B", "right": "H",
        "delta": delta, "direction": (delta > 0) - (delta < 0),
        "groups": {
            "buy": group(10000, 1, {"B": 10, "H": 5, "M": 2}, {"B": 10020, "H": 10020, "M": 10003}),
            "sale": group(20000, -1, {"B": 2, "H": 7}, {"B": 19990, "H": 19990}),
            "matched": group(10000, 1, {"B": 7, "H": 7}, {"B": 10001, "H": 10001}),
        },
    }


class StressTests(unittest.TestCase):
    def test_exact_extrema_and_common_third_book_cap(self):
        r = stress(case(), 10)
        values = [200000 - 50015 * buy + 49985 * sale for buy, sale in product(range(4), range(11))]
        self.assertEqual((r["low"], r["high"]), (min(values), max(values)))
        self.assertEqual((r["margin"], r["status"]), (49955, "PASS"))
        self.assertEqual((r["steps"], r["extra"]), ({"buy": 3}, {"B": 300090, "H": 150045}))
        self.assertEqual(r["largest"], "buy")
        self.assertEqual(r["largest_detail"]["binding_limits"], ["M"])
        self.assertIn("Общий сдвиг ограничен старым лимитом M", render(r))

    def test_negative_delta_uses_high_and_sale_fee_softens_harm(self):
        r = stress(case(-400000), 10)
        self.assertEqual((r["low"], r["high"], r["margin"], r["status"]), (-550045, 99850, -99850, "FAIL"))
        self.assertEqual((r["steps"], r["extra"]), ({"sale": 10}, {"B": 199940, "H": 699790}))
        self.assertEqual(r["largest_detail"]["effective_bp"], "5")

    def test_touch_and_initial_tie_have_no_strict_guarantee(self):
        touch = stress(case(150045), 10)
        self.assertEqual((touch["low"], touch["margin"], touch["status"]), (0, 0, "FAIL"))
        tie = stress(case(0), 10)
        self.assertEqual((tie["margin"], tie["status"], tie["steps"], tie["largest"]), (0, "FAIL", {}, None))

    def test_fractional_tick_boundary_and_published_purchase_scale(self):
        c = case()
        c["groups"] = {"x": group(9346, 1, {"B": 105}, {"B": 9923})}
        boundary = Fraction(10000, 9346)
        below = stress(c, boundary - Fraction(1, 100000))
        exact = stress(c, boundary)
        full = stress(c, 10)
        self.assertEqual((below["steps"], exact["steps"]), ({}, {"x": 1}))
        self.assertEqual(exact["bp"], str(boundary))
        self.assertEqual((full["steps"], full["extra"]["B"]), ({"x": 9}, 9452835))

    def test_unavailable_price_and_contradictory_cap_are_distinct(self):
        c = case()
        c["groups"]["buy"]["p"] = None
        r = stress(c, 10)
        self.assertEqual((r["status"], r["unknown_groups"], r["margin"]), ("UNKNOWN", ["buy"], None))
        c = case()
        c["groups"]["buy"]["cap"] += 1
        with self.assertRaisesRegex(ValueError, "STOP общий предел"):
            stress(c, 10)


if __name__ == "__main__":
    unittest.main()
