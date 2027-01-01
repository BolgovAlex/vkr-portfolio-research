from fractions import Fraction
from itertools import product
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r206 import feed
from r206.results.sol_4 import api


def _fill(q, p):
    return {"q": q, "price": p, "fee": 3 * abs(q) * p if q else 0}


def _state():
    orders = {
        "BUY": {"sent": 2, "m": 2500, "limit": 2600},
        "SELL": {"sent": -1, "m": 2500, "limit": 2450},
        "FREE": {"sent": -1, "m": 1000, "limit": 900},
        "REFUSED": {"sent": -1, "m": 1000, "limit": 900},
    }
    start = 86_024_000
    reserve = sum(feed.reserve(o, o["limit"]) for o in orders.values())
    return {
        "book": "B", "signal": "2020-06-11", "execution": "2020-06-12",
        "orders": orders, "start": start, "budget": 215_060, "reserve": reserve, "slack": start - reserve,
        "fills": {"BUY": _fill(1, 2510), "SELL": _fill(-1, 2460),
                  "FREE": _fill(-1, 1001), "REFUSED": _fill(0, None)},
    }


class ObstaclesTest(unittest.TestCase):
    def test_exact_budget_partial_fill_and_favorable_execution(self):
        c = _state()
        r = api.obstacles(c)
        self.assertEqual((r["weight"], r["risk_all"], r["rejected"]), (60_000_000, 622_440, 1))
        self.assertEqual((r["impossible"], r["count_impossible"]), (25_000_000, 1))
        self.assertEqual(r["impossible_rows"][0]["security"], "SELL")
        self.assertEqual(r["zero_cost_weight"], 10_000_000)
        self.assertEqual(r["by_side"]["BUY"]["risk_all"], r["budget"])
        self.assertEqual(r["fractional"], "35000000")
        self.assertEqual(r["split"]["whole"], 10_000_000)
        self.assertEqual(r["phase"], "PLAN_CLOSE_3")

        c["fills"]["BUY"]["price"] = None
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            api.obstacles(c)

    def test_fraction_of_impossible_row_and_exact_split_solver(self):
        items = [
            {"security": "A", "side": "BUY", "u": 7, "v": 20},
            {"security": "B", "side": "BUY", "u": 5, "v": 10},
            {"security": "F", "side": "BUY", "u": 0, "v": 4},
        ]
        raw = api._fractional(items, 5)
        self.assertEqual(Fraction(raw["weight"]), Fraction(128, 7))
        self.assertEqual(raw["partial"]["take"], "5/7")
        self.assertEqual(api._fractional(items[1:], 5)["weight"], "14")

        sides = [
            {"security": name, "side": "SELL", "u": u, "v": v}
            for name, u, v in (("A", 6, 12), ("B", 5, 9), ("C", 5, 9), ("F", 0, 4))
        ]
        brute = max(
            sum(v["v"] for v, use in zip(sides, bits) if use)
            for bits in product((0, 1), repeat=len(sides))
            if sum(v["u"] for v, use in zip(sides, bits) if use) <= 10
        )
        self.assertEqual(api._whole_half(sides, Fraction(21, 2)), {"weight": brute, "used": 10, "selected": ["B", "C", "F"]})
        self.assertEqual(brute, 22)
        self.assertEqual(api._fractional(sides, 10)["whole_prefix_weight"], 16)

    def test_published_key_result_and_split_witness(self):
        r = api.study()
        books = r["summary"]["by_book"]
        self.assertEqual((len(r["cases"]), r["summary"]["status_by_fractional"]), (36, "FAIL"))
        self.assertEqual(sum(row["fills"] for row in books.values()), 409)
        self.assertEqual(sum(row["count_impossible"] for row in books.values()), 11)
        self.assertEqual(books["B"]["impossible"], 45_125_410_000)
        self.assertLess(Fraction(books["B"]["shares"]["singleton_bound"]), Fraction(19, 20))
        self.assertTrue(all(b["rules_out_95"]["fractional"] for b in books.values()))

        b = r["cases"]["B/2020-04-30"]
        self.assertEqual((b["budget"], b["impossible"], b["count_impossible"]), (276_556_972, 10_569_510_000, 1))
        self.assertEqual(b["fractional_witness"]["partial"]["security"], "CUSIP.61174X109")
        self.assertEqual(b["fractional_witness"]["partial"]["take"], "48409031/394643376")
        self.assertEqual(b["filtered_fractional"], "55580690000")
        self.assertEqual(b["split"]["whole"], 43_671_520_000)
        self.assertTrue(all(x["half_whole"]["used"] <= Fraction(b["split"]["half_budget"]) for x in b["by_side"].values()))
