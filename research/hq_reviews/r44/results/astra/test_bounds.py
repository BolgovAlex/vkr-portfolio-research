"""Искусственные тесты, точные суммы и полный перебор малой области"""
from fractions import Fraction as Q
from itertools import product
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from nav import Book, METRICS, Position, Range, delta, extrema, fill, metric, reconcile
from source import synthetic

DOMAINS = {"x": Range(100, 103, "BUY"), "y": Range(110, 108, "SELL")}


def book(x, y):
    positions = dict(x=x, y=y)
    return Book(Q(101)+x.held+Q(11*y.held, 10), Q(100), Q(1), Q("0.75"), Q(50), positions)


BOOKS = {"H": book(Position(4, 2), Position(3, -3)),
         "B": book(Position(5, 1), Position(2, 0)),
         "M": book(Position(0, 0), Position(4, -1))}


class Tests(unittest.TestCase):
    def test_limit_and_next_cent(self):
        for p, expected in ((100, 7), (102, 7), (103, 7), (104, 0)):
            self.assertEqual(fill(7, p, 103), expected)
        for p, expected in ((110, -3), (109, -3), (108, -3), (107, 0)):
            self.assertEqual(fill(-3, p, 108), expected)
        self.assertEqual(fill(0, 100, 103), 0)

    def test_jump_and_no_order(self):
        d = DOMAINS["x"]
        self.assertEqual(delta(Position(0, 5), d, 103), Q("-0.001545"))
        self.assertEqual(delta(Position(0, 5), d, 104), 0)
        self.assertEqual(delta(Position(4, 0), d, 104), Q("0.16"))
        with self.assertRaisesRegex(ValueError, "outside"):
            delta(Position(4, 0), d, 105)

    def test_small_exhaustive(self):
        limits, vectors, _ = extrema(BOOKS, DOMAINS)
        points = {}
        for x, y in product(range(100, 105), range(107, 111)):
            # Прямой баланс без вызова функции исполнения
            nav = {}
            for m, b in BOOKS.items():
                buy = b.positions["x"].change if x < 104 else 0
                sell = -b.positions["y"].change if y > 107 else 0
                stock = (b.positions["x"].held+buy)*x+(b.positions["y"].held-sell)*y
                nav[m] = Q(101)+Q(stock, 100)-Q(10003*buy*x, 10**6)+Q(9997*sell*y, 10**6)
            points[x, y] = {k: metric(k, nav) for k in METRICS}
        self.assertEqual(len(points), 20)
        for k in METRICS:
            values = [r[k] for r in points.values()]
            self.assertEqual(limits[k], (min(values), max(values)))
            for i, edge in enumerate(("MIN", "MAX")):
                v = vectors[k, edge]
                self.assertEqual(points[v["x"], v["y"]][k], limits[k][i])

    def test_one_price_for_both(self):
        common = dict.fromkeys("HBM", BOOKS["H"])
        limits, _, _ = extrema(common, DOMAINS)
        self.assertLess(limits["H"][0], limits["H"][1])
        self.assertEqual(limits["B-H"], (0, 0))

    def test_transfer_independent_of_sale(self):
        for y in (107, 108, 110):
            p = dict(x=103, y=y)
            keep, close = (reconcile(BOOKS["H"], DOMAINS, p, mode) for mode in ("KEEP", "PLAN_CLOSE"))
            self.assertEqual(close["nav_by_balance_usd"], keep["nav_by_delta_usd"])
            self.assertEqual(Q(close["cash_close_usd"])-Q(keep["cash_close_usd"]), Q("0.75"))
            self.assertEqual(Q(keep["rights_close_usd"])-Q(close["rights_close_usd"]), Q("0.75"))
            self.assertEqual(Q(keep["proceeds_usd"]) > 0, y >= 108)

    def test_no_funding_from_sales_or_fe(self):
        b = Book(Q(103), Q(1), Q(1), Q(1), Q(1), BOOKS["H"].positions)
        with self.assertRaisesRegex(ValueError, "funding"):
            reconcile(b, DOMAINS, dict(x=100, y=110), "PLAN_CLOSE")

    def test_strict_before_prices(self):
        stop = reconcile(None, None, None, "STRICT")
        self.assertEqual((stop["status"], stop["price_reads"]), ("STOP", 0))

    def test_missing_prices_and_duplicate(self):
        with self.assertRaisesRegex(ValueError, "vector"):
            reconcile(BOOKS["H"], DOMAINS, dict(x=100), "KEEP")
        raw = b"case,security_id,close_cents,scope\n"+b"MARK,x,100,SYNTHETIC_ONLY\n"*2
        with self.assertRaisesRegex(ValueError, "key"):
            synthetic(raw, DOMAINS)


if __name__ == "__main__":
    unittest.main(verbosity=2)
