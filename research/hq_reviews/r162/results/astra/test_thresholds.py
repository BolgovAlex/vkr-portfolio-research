"""Синтетические проверки календаря без чтения производных входов"""

from itertools import combinations
from math import inf, log, nextafter, prod
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r162 import feed
from r162.results.astra import api, checks
from r162.results.astra.run import _supported


def _toy():
    # Из шести возможных месяцев первые три дороги H, последние три дороги M
    ratio = 1.001
    rows = []
    for t in range(6):
        books = {}
        for key in feed.BOOKS:
            hit = (key == "H" and t < 3) or (key == "M" and t >= 3)
            factor = 1 / ratio if hit else 1.0
            points = {(3, 0): dict(A=1.0, z=0.0), (3, 10): dict(A=factor, z=log(factor))}
            power = {"H": 2, "E": 2, "B": -2, "M": 0}[key] if t == 0 else 0
            books[key] = dict(G=ratio**power, points=points)
        rows.append(dict(books=books))
    return rows


def _brute(rows, pair, dates):
    def capital(book):
        return prod(
            entry["G"] * entry["points"][3, 10 if t in dates else 0]["A"]
            for t, entry in enumerate(r["books"][book] for r in rows)
        )
    return log(capital(pair[0]) / capital(pair[1]))


class CalendarTests(unittest.TestCase):
    def test_all_subsets_and_both_signs(self):
        rows = _toy()
        for pair in feed.PAIRS:
            base = feed.gap(rows, pair, 3, 10)
            effects = feed.effects(rows, pair, 3, 10)
            answer = api._first(base, effects)
            first = reverse = None
            initial = api._sign(_brute(rows, pair, ()))
            scores = []
            for k in range(len(rows) + 1):
                scores.extend(_brute(rows, pair, subset)
                              for subset in combinations(range(len(rows)), k))
                for side, truth in (("low", min(scores)), ("high", max(scores))):
                    got = checks._edge(rows, pair, 3, 10, k, side)
                    self.assertAlmostEqual(got, truth, places=13)
                if initial:
                    worst = min(initial * x for x in scores)
                    if first is None and worst <= feed.TIE:
                        first = k
                    if reverse is None and worst < -feed.TIE:
                        reverse = k
            self.assertEqual(answer, dict(base_sign=initial, lost=first, reversed=reverse))
            checks._verify_pair(rows, pair, 3, 10, answer)

    def test_equal_effects_tie_and_reversal(self):
        rows = _toy()
        self.assertEqual(feed.calendar(rows, "HM", 3, 10, 2), (0, 1))
        self.assertEqual(feed.calendar(rows, "BM", 3, 10, 2, "high"), (3, 4))
        for pair, sign in (("HM", 1), ("BM", -1)):
            self.assertEqual(
                api._first(feed.gap(rows, pair, 3, 10), feed.effects(rows, pair, 3, 10)),
                dict(base_sign=sign, lost=2, reversed=3),
            )
        self.assertEqual(api._first(0, [-1]), dict(base_sign=0, lost=None, reversed=None))
        self.assertEqual(api._first(-1, [-2, 0]), dict(base_sign=-1, lost=None, reversed=None))
        self.assertEqual(api._first(1, [-2]), dict(base_sign=1, lost=1, reversed=1))

    def test_inclusive_tie_boundary(self):
        t = feed.TIE
        for sign in (-1, 1):
            self.assertEqual(api._sign(sign * nextafter(t, inf)), sign)
            self.assertEqual(api._sign(sign * t), 0)
            self.assertEqual(api._first(2*t*sign, [-t*sign, -t*sign, -t*sign, -t*sign]),
                             dict(base_sign=sign, lost=1, reversed=4))

    def test_universal_bound_is_attained(self):
        # Продажа всех прежних бумаг и покупка полностью нового состава
        for f, s in feed.GRID:
            def capital(bp):
                return feed.point((0.0,)*8, 1.0, (0.1,)*8, f, bp)["A"]
            loss = log(capital(0) / capital(s))
            self.assertAlmostEqual(loss, checks.limit(f, s, 1), places=13)
            self.assertEqual(feed.point((0.08,), 0, (0.08,), f, s)["A"], 1.0)
        self.assertAlmostEqual(10000 * checks.limit(3, 10, 27), 486.06168265, places=8)

    def test_small_recovered_differences(self):
        left = [1.0] * 8
        right = [0.0] * 4 + [1.0] * 4
        self.assertTrue(_supported(left))
        self.assertFalse(_supported(a - b for a, b in zip(left, right, strict=True)))
        self.assertTrue(_supported([feed.EPS * 2] * 5))
