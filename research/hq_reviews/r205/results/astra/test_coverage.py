"""Проверки общего критерия, точного порога и границ учета"""

from fractions import Fraction
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r205 import feed
from r205.results.astra import api


class Coverage(unittest.TestCase):
    def test_primary_and_calendar(self):
        replies = feed.replies
        with patch.object(feed, "boundary", wraps=feed.boundary) as bound:
            def open_after_limits():
                self.assertEqual(bound.call_count, 431 * len(feed.BUDGETS))
                return replies()

            with patch.object(feed, "replies", side_effect=open_after_limits):
                result = api.study()
        s = result["summary"]
        self.assertEqual((s["status"], s["min_integer_bp"]), ("FAIL", 282))
        self.assertEqual(len(s["without_signal"]), 12)
        self.assertTrue(all(v["status"] == "FAIL" for v in s["without_signal"].values()))
        expected = {
            "H": (423026310000, 607665700000, 136, 7, 261),
            "B": (686580190000, 890003990000, 130, 8, 282),
            "M": (442466930000, 632991350000, 143, 7, 261),
        }
        records = list(feed.cases())
        for book, (compatible, weight, fills, rejected, minimum) in expected.items():
            r = s["by_book"][book]
            a = r["budgets"]["100"]
            self.assertEqual((a["compatible"], a["weight"], a["fills"], a["rejected"]),
                             (compatible, weight, fills, rejected))
            self.assertEqual(Fraction(a["share"]), Fraction(compatible, weight))
            self.assertEqual(r["threshold"]["min_integer_bp"], minimum)
            self.assertEqual(r["by_phase"]["before_scenario"]["threshold"]["min_integer_bp"], 374)
            self.assertTrue(all(d["status"] == "FAIL" for d in r["without_signal"].values()))
            # Проверка соседних бюджетов суммированием расходов на все акции строки
            masses = {minimum - 1: 0, minimum: 0}
            for c in records:
                if c["book"] != book:
                    continue
                self.assertEqual(api.coverage(c, 100), result["cases"][c["id"]])
                for line in feed.lines(c):
                    q = line["q"]
                    if q:
                        w = abs(q) * line["m"] * feed.CENT
                        cost = q * (line["price"] - line["m"]) * feed.CENT + line["fee"]
                        for b in masses:
                            if 10000 * cost <= b * w:
                                masses[b] += w
            self.assertLess(20 * masses[minimum - 1], 19 * weight)
            self.assertGreaterEqual(20 * masses[minimum], 19 * weight)

    def test_equal_budget_both_sides(self):
        c: dict = dict(signal="1", execution="2", orders={
            "X": dict(sent=10, m=10003, limit=10110),
            "Y": dict(sent=-9, m=9997, limit=9800),
        }, fills={
            "X": dict(q=2, price=10100, fee=60600),
            "Y": dict(q=-1, price=9900, fee=29700),
        })
        self.assertEqual(api.coverage(c, 99)["compatible"], 0)
        self.assertEqual(api.coverage(c, 100)["compatible"], 300030000)
        c["fills"]["Y"]["fee"] += 1
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.coverage(c, 100)

    def test_tied_group_and_negative_cost(self):
        rows = [dict(rate=Fraction(-1), weight=94),
                dict(rate=Fraction(21, 2), weight=3),
                dict(rate=Fraction(21, 2), weight=3)]
        t = api._threshold(rows)
        self.assertEqual((t["min_bp"], t["min_integer_bp"]), ("21/2", 11))
        self.assertEqual((t["weight_before"], t["group_weight"], t["weight_through"]), (94, 6, 100))
        rows[0]["weight"] = 114
        self.assertEqual(api._threshold(rows)["min_bp"], "0")
        self.assertEqual(api._coverage(rows, 0)["status"], "PASS")

    def test_no_denominator_or_price(self):
        c: dict = dict(signal="1", execution="2", orders={"X": dict(sent=1, m=1, limit=1)},
                 fills={"X": dict(q=0, price=None, fee=0)})
        refused = api.coverage(c, 0)
        self.assertEqual((refused["rejected"], refused["weight"], refused["share"]), (1, 0, None))
        self.assertEqual(refused["status"], "UNKNOWN")
        c["fills"]["X"] = dict(q=1, price=1, fee=3)
        self.assertEqual(api.coverage(c, 0)["share"], "0")
        c["fills"]["X"]["price"] = None
        self.assertEqual(api.coverage(c, 100)["status"], "UNKNOWN")
        c["fills"].clear()
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.coverage(c, 100)
