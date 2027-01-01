"""Проверка границы и раздельных цен на вымышленном портфеле"""

from fractions import Fraction as Q
from itertools import product
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r163 import feed
from r163.results.astra import api
from r163.results.astra.run import _verify


# Последняя позиция полностью выходит, ее доля может обозначать группу выходов
C = Q(5004, 100000)
OLD = (Q(9988, 100000), Q(0), Q(85008, 100000))
GOAL = (Q(1, 10), Q(1, 10), Q(0))


def _point(b1, b2, s1, exit_shift):
    # Проверим оба возможных направления первой сделки без итераций по A
    fee = Q(1, 1000)
    buy = [(1 + fee) * (1 + Q(i, 10000)) for i in (b1, b2)]
    sale = [(1 - fee) * (1 - Q(i, 10000)) for i in (s1, exit_shift)]
    for first in (buy[0], sale[0]):
        unit = (first, buy[1], sale[1])
        num = C + sum(p * c for p, c in zip(unit, OLD, strict=True))
        den = 1 - sum(GOAL) + sum(p * w for p, w in zip(unit, GOAL, strict=True))
        a = num / den
        diff = a * GOAL[0] - OLD[0]
        if (diff >= 0) != (first == buy[0]):
            continue
        paid = max(diff, 0) * buy[0] + a * GOAL[1] * buy[1]
        received = max(-diff, 0) * sale[0] + OLD[2] * sale[1]
        if C + received - paid != a * (1 - sum(GOAL)):
            raise AssertionError("Баланс вымышленного счета")
        return a, paid, received
    raise AssertionError("Нет согласованного направления")


def _entry() -> dict:
    c = (float(OLD[0]), 0.0)
    e = float(OLD[2])
    w = (0.1, 0.1)
    points = {}
    for f in feed.FEES:
        for price in feed.SYM:
            points[f, price] = feed.old.point(c, e, w, f, price)
        points[f, feed.BUY] = feed.buy_only(c, e, w, f)
    return dict(cash=float(C), weight=sum(w), points=points,
                base={f: 20.0 for f in feed.FEES})


class CapacityTests(unittest.TestCase):
    def test_all_independent_shifts(self):
        points: dict = {r: _point(*r) for r in product((0, 5, 10), repeat=4)}
        buy = points[10, 10, 0, 0]
        hot = points[10, 10, 10, 10]
        self.assertGreater(buy[0] * GOAL[0], OLD[0])
        self.assertLess(hot[0] * GOAL[0], OLD[0])
        self.assertLess(hot[1], buy[1])
        entry = _entry()
        for pct in feed.GRID:
            def demand(p):
                return p[1] - C - Q(pct, 100) * p[2]
            worst = max(map(demand, points.values()))
            self.assertEqual(worst, max(demand(buy), demand(hot)))
            actual = api._peaks([entry], 10, pct)
            self.assertAlmostEqual(actual["box"], float(20 * max(worst, 0)), places=12)
        for key, point in points.items():
            for i, shift in enumerate(key):
                if shift < 10:
                    worse = key[:i] + (shift + 5,) + key[i+1:]
                    self.assertGreaterEqual(point[0], points[worse][0])

    def test_half_can_fail_only_in_box(self):
        # Один искусственный вход после условного роста размещенной части
        entry = _entry()
        rows = [dict(books=dict.fromkeys(feed.BOOKS, entry))]
        result = api.capacity(rows)
        _verify(rows, result)
        self.assertEqual(result["10"]["H"]["0"]["sym"], [True, True, True, False, False])
        self.assertEqual(result["10"]["H"]["0"]["box"], [True, True, False, False, False])
        self.assertTrue(all(result["10"]["H"]["100"]["box"]))
        for price, expected in ((feed.BASE, 0.49989928), (feed.HOT, 0.49969803),
                                (feed.BUY, 0.50069920)):
            self.assertAlmostEqual(10 * feed.demand(entry, 10, price, 0), expected, places=8)

    def test_boundary_and_upper_cap(self):
        exact, allowed = api._boundary(1.0)
        self.assertEqual(exact, Q(1, 2))
        self.assertEqual(allowed, (1 + Q(feed.EPS)) / 2)
        self.assertTrue(feed.funded(1.0, 50))
        self.assertFalse(feed.funded(1.0 + 4 * feed.EPS, 50))
        self.assertEqual(api._boundary(0), (1, 1))
        self.assertEqual(api._boundary(feed.EPS)[1], 1)
        self.assertLess(api._boundary(2 * feed.EPS)[1], 1)
        self.assertTrue(feed.funded(100, 0))
        with self.assertRaises(ValueError):
            api.capacity([])

    def test_grid_at_rounded_cash_limit(self):
        # Прямое сравнение платежа в feed включает касание с допуском
        payment = 0.5 + feed.EPS
        points = {(f, p): dict(payment=payment, proceeds=payment + 0.2 * 0.999)
                  for f in feed.FEES for p in feed.BOX}
        e = dict(cash=0.0, base=dict.fromkeys(feed.FEES, 2.0), points=points)
        result = api.capacity([dict(books=dict.fromkeys(feed.BOOKS, e))])
        self.assertTrue(feed.funded(2 * payment, 50))
        self.assertTrue(result["10"]["H"]["0"]["box"][2])
        self.assertFalse(result["10"]["H"]["0"]["box"][3])

    def test_one_expensive_month_is_enough(self):
        # Сначала вычисляется потребность, затем переносится капитал
        entry = _entry()
        for pct in feed.GRID:
            for mode, prices in (("sym", feed.SYM), ("box", feed.BOX)):
                first = entry["points"][10, feed.BASE]["A"]
                growth = (2.0, 1.4, 0.9)
                v = 1.0
                entries = []
                for g in growth:
                    entries.append(dict(entry, base={10: v}))
                    v *= first * g
                bound = api._peaks(entries, 10, pct)[mode]
                maximum = one = 0.0
                for path in product(prices, repeat=len(entries)):
                    v, peak = 1.0, 0.0
                    for p, g in zip(path, growth, strict=True):
                        peak = max(peak, v * feed.demand(entry, 10, p, pct))
                        v *= entry["points"][10, p]["A"] * g
                    maximum = max(maximum, peak)
                    if sum(p != feed.BASE for p in path) <= 1:
                        one = max(one, peak)
                self.assertAlmostEqual(bound, maximum, places=13)
                self.assertEqual(maximum, one)
