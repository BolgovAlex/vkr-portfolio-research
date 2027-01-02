"""Пороги ES95, воспроизведение примеров и проверка строгого края"""

from fractions import Fraction as F
from itertools import product
import unittest

import api
from api import feed


def replay(g, point, q):
    """Проверка по напечатанным множителям, от наибольшей потери"""
    u, v = F(point["u"]), F(point["v"])
    if not (1 / q <= u <= q and 1 / q <= v <= q):
        raise AssertionError("выход за прямоугольник")
    levels = {2019: u, 2020: v}
    ratios = [x * levels.get(y, 1) / levels.get(y - 1, 1) for y, x in g.items()]
    first, second = sorted((1 - x for x in ratios), reverse=True)[:2]
    return (4 * first + second) / 5


class AnnualTail(unittest.TestCase):
    def test_thresholds(self):
        flat = feed.cases()[1]
        for k in feed.BOOKS:
            g = api._rates(flat["books"][k])
            d = min(g[y] for y in g if y <= 2018)
            # До 1,25 только 2020 год способен стать хуже 2008
            self.assertEqual(d, g[2008])
            self.assertGreater(d, F(3, 4))
            self.assertGreater(min(g[2019], g[2021]) / F("1.25"), d)
            boundary2 = 4 * g[2020] / (F(15, 4) - d)
            result = api._bridge(g)
            p = result["first"]
            self.assertEqual(p["status"], "BRACKET")
            lo, hi = F(p["lo_q"]), F(p["hi_q"])
            self.assertTrue(1 <= lo < hi <= F("1.25"))
            self.assertLessEqual(hi - lo, F("1e-8"))
            self.assertTrue(lo ** 2 <= boundary2 < hi ** 2)
            self.assertGreater(replay(g, p, hi), F(1, 4))
            self.assertEqual(result["first_years"], [2020, 2008])

            # На этих счетах внутренние точки не могут улучшить углы до q = 3
            self.assertLess(d ** 2 * 3, 4 * g[2020] * min(g[2019], g[2021]))
            for key, point in result["grid"].items():
                q = F(key)
                corners = (replay(g, dict(u=u, v=v), q)
                           for u, v in product((1 / q, q), repeat=2))
                worst = max(corners)
                self.assertLess(abs(worst - replay(g, point, q)), F("1e-22"))
                self.assertLessEqual(abs(100 * worst - F(point["worst_pct"])), F("5e-13"))
            if k in ("B", "M"):
                expected = {"B": "25.636373532881", "M": "27.558129246708"}
                self.assertEqual(result["grid"]["1.25"]["worst_pct"], expected[k])

    def test_edge_beats_corners(self):
        g = {y: F("2.30") for y in range(1997, 2022)}
        g.update({2019: F("0.46"), 2021: F(3)})
        q = F("1.25")
        for a, b in ((2019, 2020), (2021, 2020)):
            corners = [replay(g, dict(u=u, v=v), q)
                       for u, v in product((1 / q, q), repeat=2)]
            self.assertEqual(max(corners), F("0.2456"))
            point = api._point(g, q)
            self.assertEqual(replay(g, point, q), F("0.264"))
            self.assertEqual(F(point["worst_pct"]), F("26.4"))
            self.assertEqual(api._tail(api._stress(g, F(point["u"]), F(point["v"])))[1:], (a, b))
            g[2019], g[2021] = g[2021], g[2019]

    def test_ties_and_strict_boundary(self):
        g = {y: F("0.75") for y in range(1997, 2019)}
        self.assertEqual(api._tail(g), (F(1, 4), 1997, 1998))
        g.update({y: F("6.75") for y in (2019, 2020, 2021)})
        self.assertEqual(api._first(g), {"status": "NONE"})
        g[2001] -= F("1e-20")
        self.assertEqual(api._first(g)["status"], "BASE")
