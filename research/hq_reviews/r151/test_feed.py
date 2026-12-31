"""Вымышленные проверки переменной оценки, ликвидности и сроков"""

from fractions import Fraction as Q
from itertools import product
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r151 import feed


def demo(missing=True):
    prev = (Q(101),) + (Q(97),) * 10
    src = dict(
        history=(*prev, Q(100)),
        day="TEST",
        book="H",
        ready=True,
        c=(Q(92, 1000), Q(78, 1000), Q(7, 100), Q(0)),
        e=Q(1, 10),
        due=Q(303, 400),
        remaining=Q(3, 4),
    )
    q = (Q(0), Q(1, 10), Q(4, 100), Q(6, 100))
    src["plans"] = {0: {"best": {"q": q}, "simple": {"q": q}}}
    marks = [(Q(1), "OK")] * 4
    if missing:
        marks[:2] = [(None, "NO_PATH")] * 2
    return feed.old.prepare(src, marks), prev


class TestBounds(unittest.TestCase):
    def test_orders(self):
        r = feed.prepare(*demo())
        n = r["plans"]["K"]["n"]
        self.assertEqual(feed.signed(r, n), (None, None, -3, 6))
        self.assertEqual(r["free0"], Q(66, 100))
        with self.assertRaises(ValueError):
            feed.scores(r, (0, 1, 4, 6))

    def test_known(self):
        src, prev = demo(False)
        r = feed.prepare(src, prev)
        n = r["plans"]["J"]["n"]
        expected = feed.old.scores(src, n)
        for d in feed.RADII:
            got = feed.scores(r, n, d)
            old = min(got.pop("past"), got.pop("current"))
            self.assertEqual(dict(got, remaining=old), expected)

    def test_clock(self):
        src, prev = demo()
        with self.assertRaises(ValueError):
            feed.prepare(src, prev[1:] + (prev[0],))

    def test_vertices(self):
        r = feed.prepare(*demo())
        n = r["plans"]["K"]["n"]
        for d in feed.RADII:
            observed = []
            for a, b, s, p in product((1 - d, 1 + d), (1 - d, 1 + d), (2, 3), range(7)):
                pos = (Q(92, 1000) * a, Q(78, 1000) * b, Q(7 - s, 100), Q(p, 100))
                nav = Q(83, 100) + pos[0] + pos[1]
                stock = sum(pos)
                free = Q(66, 100) - (1 + feed.F) * Q(p, 100)
                cash = free + (1 - feed.F) * Q(10 + s, 100)
                net = cash + stock
                rest = feed.KEEP * (stock - max(pos))
                observed.append(
                    (
                        free,
                        cash + rest - r["due"],
                        cash + (1 - feed.F) * rest - r["past"],
                        cash + (1 - feed.F) * rest - feed.KEEP * nav,
                        net / 10 - max(pos),
                        4 * net / 5 - stock,
                    )
                )
            expected = dict(zip(feed.CHECKS, map(min, zip(*observed)), strict=True))
            self.assertEqual(feed.scores(r, n, d), expected)
            if d == feed.PRIMARY:
                self.assertLess(expected["issuer"], 0)
                self.assertGreater(
                    (1 + d * r["C"] - feed.F * Q(19, 100)) / 10 - Q(92, 1000) * (1 + d),
                    0,
                )


if __name__ == "__main__":
    unittest.main()
