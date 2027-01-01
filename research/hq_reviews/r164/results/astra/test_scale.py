"""Проверки на искусственной корзине с точным поиском по линейным участкам"""

from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r164 import feed
from r164.results.astra import api
from r164.results.astra.run import _verify


F = Q(1, 1000)


def _last_scale(c, e, w, bp, wait=False):
    """Пересечение с границей на каждом отрезке постоянных сторон сделок"""
    cash = 1 - e - sum(c)
    s = Q(bp, 10000)

    def amounts(a):
        diff = [a * weight - old for old, weight in zip(c, w, strict=True)]
        pay = (1 + F) * sum((max(0, d) for d in diff), Q(0))
        sale = (1 - F) * (e + sum(max(0, -d) for d in diff))
        return pay, sale

    def spare(a):
        pay, sale = amounts(a)
        late = pay if wait else max(pay - cash, 0)
        return cash + sale - pay - s * late - a * (1 - sum(w))

    nodes = {Q(0), Q(1)}
    for old, weight in zip(c, w, strict=True):
        if 0 < old < weight:
            nodes.add(old / weight)
    edges = sorted(nodes)
    if not wait:
        for lo, hi in zip(edges, edges[1:]):
            x, y = amounts(lo)[0], amounts(hi)[0]
            if x < cash < y:
                nodes.add(lo + (hi - lo) * (cash - x) / (y - x))
    edges = sorted(nodes)
    feasible = [a for a in edges if spare(a) >= 0]
    for lo, hi in zip(edges, edges[1:]):
        x, y = spare(lo), spare(hi)
        if x > 0 > y:
            feasible.append(lo + (hi - lo) * x / (x - y))
    best = max(feasible)
    if spare(best) != 0:
        raise AssertionError("Нет касания")
    return best


def _entry(c, e, w):
    item = dict(c=tuple(map(float, c)), e=float(e), x=tuple(map(float, w)), fee=0.0)
    return feed.decision(item)[0]


class TwoStages(unittest.TestCase):
    def test_exact_pieces_and_change_of_side(self):
        c = (Q(9989, 100000), Q(0))
        w = (Q(1, 10), Q(1, 10))
        e = Q(85, 100)
        entry = _entry(c, e, w)
        self.assertTrue(entry["delayed"])
        for bp in feed.BPS:
            for rule in ("split", "wait"):
                direct = _last_scale(c, e, w, bp, rule == "wait")
                packet = entry["plans"][bp][rule]
                self.assertAlmostEqual(packet["A"], float(direct), delta=1e-12)
                if rule == "split":
                    self.assertEqual(direct * w[0] > c[0], bp <= 25)
        split = entry["plans"][10]["split"]
        self.assertAlmostEqual(split["A"], 0.99900019001, places=10)
        self.assertAlmostEqual(split["first"], 0.05011, places=12)
        for z in (0, 5, 10):
            actual = 1 - feed.FEE * (split["P"] + split["S"]) - z * split["D"] / 10000
            self.assertAlmostEqual(actual - split["A"], (10 - z) * split["D"] / 10000)

    def test_cash_contact_and_full_exit(self):
        w = Q(1, 10)
        cash = w * (1 - F**2) / (1 - w * F**2)
        a = _last_scale((Q(0),), 1 - cash, (w,), 100)
        self.assertEqual((1 + F) * a * w, cash)
        self.assertEqual(a, _last_scale((Q(0),), 1 - cash, (w,), 0))
        corner = feed.solve((0,), float(1 - cash), (float(w),), float(cash), 100)
        self.assertAlmostEqual(corner["D"], 0, places=14)
        empty = _entry((0.2,), 0.6, (0.0,))
        self.assertFalse(empty["delayed"])
        p = empty["plans"][100]["split"]
        self.assertEqual(p["stock"], 0)
        self.assertAlmostEqual(p["A"], 1 - feed.FEE * 0.8)

    def test_calendar_with_and_without_first_payment(self):
        both = _entry((0,), 0.96, (0.1,))
        no_cash = _entry((0,), 1, (0.1,))
        now = _entry((0,), 0, (0.1,))
        exit_only = _entry((), 0.7, ())
        entries = [both, no_cash, now, exit_only]
        rows = [dict(books=dict.fromkeys(feed.BOOKS, e)) for e in entries]
        result = api.scale(rows)
        for book in feed.BOOKS:
            for bp in feed.BPS:
                observed = result[book][str(bp)]
                self.assertEqual(observed, dict(delayed=2, larger=int(bp > 0),
                                                smaller=0, both=1, full_equal=2 if bp else 4))
                equal = _verify(entries, bp, observed)
                self.assertEqual(equal["wait_equal"], int(bp == 0))
                self.assertEqual(equal["full_equal"], int(bp == 0))

    def test_generic_limits_allow_larger_scale(self):
        # Одна бумага с целевой долей 5%, вся исходная стоимость в деньгах
        w = Q(1, 20)
        a = _last_scale((Q(0),), Q(0), (w,), 10)
        self.assertEqual(a, 1 / (1 + F * w))
        alternative = Q(1)
        stock = alternative * w
        capital = 1 - F * stock
        self.assertGreater(alternative, a)
        self.assertLess((1 + F) * stock, 1)
        self.assertLess(stock, capital / 10)
        self.assertLess(stock, 4 * capital / 5)
        self.assertGreater(stock, capital * w)

    def test_equality_band_is_inclusive(self):
        def at(a):
            return dict(A=a, first=feed.EPS, D=1.0)
        plans = {i: dict(split=at(2 * feed.EPS), wait=at(feed.EPS)) for i in feed.BPS}
        e = dict(delayed=True, plans=plans)
        counts = api._counts([e], feed.PRIMARY)
        self.assertEqual(counts, dict(delayed=1, larger=0, smaller=0, both=0, full_equal=1))
