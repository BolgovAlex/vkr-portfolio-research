"""Вымышленные пробы с решением в начале отрезка и внутренним максимумом"""

import sys
import unittest
from decimal import Decimal as D, localcontext
from math import expm1
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r158 import feed
from r158.results.astra.api import _chord, frontier
from r158.results.astra.checks import STEP, _certify, _product_passes, check_signal


def fixture(curved: str | None = "B") -> dict:
    same = np.array([(0., .002)] * 2)
    other = np.array([(-.5, .502), (.5, -.4855)])
    base = dict(c=(.08, 0.), e=0., x=(0., .08), H=same, B=same, ready=True)
    if curved:
        base[curved] = other
    return feed.decide(feed.line.make(base, feed.RATE))


def cash() -> dict:
    base = dict(c=(), e=.15, x=(), H=None, B=None, ready=False)
    return feed.decide(feed.line.make(base, feed.RATE))


class TestFrontier(unittest.TestCase):
    def test_interior_maximum_and_smaller_root(self):
        row = fixture()
        r = row["ratios"]["B"]
        # Наибольшее произведение двух капиталов при 46/79
        self.assertLess(feed.gain(r, 0), -feed.DELTA)
        self.assertGreater(feed.gain(r, 46/79), feed.gain(r, 1))
        with localcontext() as ctx:
            ctx.prec = 55
            a, b = D(".00632"), D(".00736")
            c = D(".99944") * (D("1.005") ** (-D(1)/6)) - D(".9984")
            root = (b - (b*b - 4*a*c).sqrt()) / (2*a)
        lam = row["lambdas"]["joint"]
        self.assertLess(abs(D.from_float(lam) - root), 2 * STEP)
        self.assertAlmostEqual(lam, .02920435925754, places=12)
        self.assertAlmostEqual(_chord(row["db"]), .20157780189468, places=12)
        self.assertAlmostEqual(row["turn"]["joint"], .16 * lam)
        self.assertEqual(frontier([row]), dict(optional=1, floor=0, boosted=1, chord=1, failures=0))
        self.assertTrue(check_signal(row)["boosted"])

    def test_switch_and_calendar(self):
        h, b, floor, exit_only = fixture("H"), fixture("B"), fixture(None), cash()
        self.assertFalse(check_signal(h)["boosted"])
        self.assertTrue(check_signal(floor)["floor"])
        self.assertFalse(check_signal(exit_only)["floor"])
        self.assertGreater(exit_only["turn"]["joint"], 0)
        rows = (b,) * 100 + (h,) * 60 + (floor,) * 45 + (exit_only,) * 65
        self.assertEqual(frontier(rows), dict(optional=205, floor=45, boosted=100,
                                              chord=160, failures=0))
        self.assertEqual(frontier([b]), frontier([dict(b, actual=object(), net=object())]))

    def test_mixtures_and_broken_joint(self):
        row = fixture()
        lam = row["lambdas"]["joint"]
        for n in range(6):
            paths = row["ratios"]["H"] * n + row["ratios"]["B"] * (5 - n)
            self.assertGreaterEqual(feed.gain(paths, lam), -feed.DELTA - 1e-14)
        row["lambdas"]["joint"] = 0.
        self.assertEqual(frontier([row])["failures"], 1)
        with self.assertRaises(ValueError):
            check_signal(row)

    def test_product_and_boundary(self):
        self.assertEqual(_chord(feed.DELTA), 0.)
        self.assertEqual(_chord(-1.), 0.)
        for shift in (-1e-13, 1e-13):
            r = (expm1(-feed.DELTA + shift),)
            self.assertEqual(_product_passes(r, 0.), shift > 0)
            span = feed.bracket(r)
            _certify(r, span)
            self.assertEqual(span == (0., 0.), shift > 0)
        with self.assertRaises(ValueError):
            _certify((-.01,), (0., 0.))
        with self.assertRaises(ValueError):
            _certify((-1.,), (0., 0.))

    def test_equal_both_constraints_and_constant_turnover(self):
        a = np.array([(-.5, .502), (.5, -.4855)])
        base = dict(c=(.08, 0.), e=0., x=(0., .08), H=a, B=a, ready=True)
        s: dict = feed.decide(feed.line.make(base, feed.RATE))
        self.assertEqual(s["lambdas"]["joint"], s["lambdas"]["hist"])
        self.assertEqual(frontier([s])["boosted"], 0)
        base.update(c=(0., 0.))
        s = feed.decide(feed.line.make(base, feed.RATE))
        self.assertEqual(s["y"], s["z"])
        self.assertEqual(sum(frontier([s]).values()), 0)


if __name__ == "__main__":
    unittest.main()
