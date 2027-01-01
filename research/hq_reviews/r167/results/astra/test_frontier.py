"""Вымышленные сигналы для проверки границ финансирования"""

import sys
import unittest
from fractions import Fraction as Q
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r167 import feed
from r167.results.astra import api
from r167.results.astra.run import primary


def panel(*signals):
    saved = dict.fromkeys(feed.PAIRS, feed.ZERO)
    rows = []
    for h, b in signals:
        books = {"H": h, "B": b, "M": b}
        pairs = {}
        for name in feed.PAIRS:
            a, other = (books[k] for k in name)
            p = feed.merge(a, other, feed.HALF, saved[name])
            pairs[name] = p
            saved[name] += p["saving"]
        rows.append(dict(books=books, pairs=pairs))
    return rows


def funding(excess):
    """Покупка с отдельным выходом, превышение над EPS при нулевом зачете"""
    cash = 50 * (1 + feed.F) - feed.EPS - excess
    return feed.book(1000, (0,), (Q(".05"),), 1 - cash / 1000)


def direct(rows, alpha, bp):
    saved = feed.ZERO
    residuals = []
    for row in rows:
        a, b = row["books"]["H"], row["books"]["B"]
        p = feed.merge(a, b, alpha, saved)
        residuals.append(feed.gaps(a, b, p, Q(bp, 10000))["NET"] - feed.EPS)
        saved += p["saving"]
    return residuals


def enumerate_pieces(rows, bp):
    # Независимый способ для малых примеров - все узлы и корни между ними
    knots = {api.LOW, api.HIGH}
    for row in rows:
        a, b = row["books"]["H"], row["books"]["B"]
        for x, y in zip(a["d"], b["d"], strict=True):
            if x * y < 0:
                t = y / (y - x)
                if api.LOW < t < api.HIGH:
                    knots.add(t)
    xs = sorted(knots)
    candidates = set(xs)
    for left, right in zip(xs, xs[1:]):
        values = zip(direct(rows, left, bp), direct(rows, right, bp), strict=True)
        for u, v in values:
            if u * v < 0:
                candidates.add(left + (right - left) * u / (u - v))
    ok = [x for x in candidates if max(direct(rows, x, bp)) <= 0]
    return (min(ok), max(ok)) if ok else None


class FrontierTests(unittest.TestCase):
    def setUp(self):
        self.buyer = feed.book(1000, (0,), (Q(".06"),), 0)
        self.seller = feed.book(1000, (Q(".04"),), (0,), 0)
        self.cash = feed.book(1000, (), (), 0)

    def test_singleton_from_past_commission(self):
        both = funding(Q(".0144"))
        rows = panel((self.buyer, self.seller), (both, both), (self.cash, self.cash))
        x = Q(2, 5)
        supports = api._supports(rows, "HB")
        self.assertEqual(api._interval(supports, 0), (x, x))
        self.assertEqual(max(direct(rows, x, 0)), 0)
        for alpha in (x - Q(1, 10**20), x + Q(1, 10**20), feed.HALF):
            self.assertGreater(max(direct(rows, alpha, 0)), 0)
        self.assertEqual(api._equal_bp(rows, "HB"), 1)
        result = api.frontier(rows)["HB"]
        self.assertTrue(result["improves"])
        self.assertEqual(result["grid"]["0"], dict(pool_ok=2, net_ok=2, any_alpha=True))

    def test_singleton_away_from_breakpoints(self):
        rows = panel((funding(2), funding(-1)), (funding(-2), funding(1)))
        x = Q(1, 3)
        self.assertEqual(api._interval(api._supports(rows, "HB"), 0), (x, x))

    def test_no_common_allocation(self):
        rows = panel((funding(2), funding(-1)), (funding(-1), funding(2)))
        for row in rows:
            self.assertIsNotNone(api._interval(api._supports([row], "HB"), 0))
        self.assertIsNone(api._interval(api._supports(rows, "HB"), 0))
        self.assertFalse(api.frontier(rows)["HB"]["improves"])

    def test_enumeration_with_mixed_breakpoints(self):
        a = feed.book(1000, (Q(".09"), 0), (0, Q(".07")), Q(".9"))
        b = feed.book(1000, (0, Q(".08")), (Q(".04"), 0), Q(".91"))
        rows = panel((self.buyer, self.seller), (a, b), (funding(-1), funding(2)))
        supports = api._supports(rows, "HB")
        for bp in (0, 1, 5, 25, 100, 350, 2500, 10000):
            self.assertEqual(api._interval(supports, bp), enumerate_pieces(rows, bp))

    def test_primary_and_isolated_exits(self):
        a = feed.book(1000, (Q(".97"), 0), (0, Q(".09")), 0)
        b = feed.book(1000, (0, Q(".97")), (Q(".09"), 0), 0)
        rows = panel((a, b), (funding(Q(".03")), funding(Q(".03"))))
        result = api.frontier(rows)["HB"]
        self.assertEqual(result["crossed"], 1)
        self.assertEqual(result["grid"]["0"], dict(pool_ok=0, net_ok=2, any_alpha=True))
        self.assertEqual(primary(rows, result), dict(POOL=False, LOCK=True, NET=True))
        alone = panel((funding(Q(".03")), funding(Q(".03"))))
        self.assertFalse(api.frontier(alone)["HB"]["grid"]["0"]["any_alpha"])
        exit_only = feed.book(1000, (0,), (0,), Q(".98"))
        rows = panel((exit_only, funding(30)))
        self.assertEqual(rows[0]["pairs"]["HB"]["X"], 0)
        self.assertEqual(api.frontier(rows)["HB"]["grid"]["0"]["net_ok"], 0)

    def test_cash_pool_only_no_orders_and_small_cross(self):
        rich = feed.book(1000, (0,), (0,), 0)
        rows = panel((funding(1), rich), (self.cash, self.cash))
        result = api.frontier(rows)["HB"]
        self.assertEqual(primary(rows, result), dict(POOL=True, LOCK=False, NET=False))
        self.assertEqual(result["n"], 2)
        self.assertEqual(api._equal_bp(rows, "HB"), 0)
        self.assertFalse(result["improves"])
        # Поток ровно EPS не считается встречей, но комиссия входит в кассу
        tiny = 2 * feed.EPS / 1000
        a = feed.book(1000, (tiny,), (0,), 0)
        b = feed.book(1000, (0,), (tiny,), 0)
        both = funding(2 * feed.F * feed.EPS)
        rows = panel((a, b), (both, both))
        self.assertEqual(api._interval(api._supports(rows, "HB"), 0), (feed.HALF, feed.HALF))
        result = api.frontier(rows)["HB"]
        self.assertEqual(result["crossed"], 0)
        self.assertEqual(result["grid"]["0"]["net_ok"], 2)


if __name__ == "__main__":
    unittest.main()
