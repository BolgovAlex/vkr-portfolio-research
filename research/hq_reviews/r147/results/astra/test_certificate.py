"""Точные искусственные примеры без чтения исторического потока"""

import sys
import unittest
from fractions import Fraction as Q
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r147 import feed
from r147.results.astra.api import _bound, certificate
from r147.results.astra.run import SIGNAL, inspect, limit


class TestCertificate(unittest.TestCase):
    def test_exact_width_and_price(self):
        for slip, n in ((0, 375), (100, 34)):
            self.assertEqual(limit(slip)["max_names"], n)
            u, v = feed.rates(slip)
            self.assertGreater(_bound(n, u, v), 0)
            self.assertLess(_bound(n + 1, u, v), 0)
        self.assertNotIn("r", SIGNAL)

    def test_376_counterexample(self):
        # При исходных почти равных позициях сохранение остатков экономит обе стороны
        t, d = Q(1, 500), Q(1, 10**7)
        a = (t + d,) * 376
        c = (t + d,) * 375 + (t - 375 * d,)
        floor = Q("0.8099375") - Q(3, 4) * d
        row = dict(c=c, e=Q(0), due=Q(3, 4), remaining=floor)
        high: dict = feed.point(row, a)
        self.assertGreater(min(high["margins"][2:]), 0)
        self.assertLess(high["margins"][1], 0)
        p: dict = feed.point(row, (t,) * 376)
        self.assertEqual(p["margins"][1], 0)
        self.assertGreaterEqual(min(p["margins"]), 0)
        self.assertEqual(p["cost"], Q(3, 4) * d)
        same: dict = feed.point(row, c)
        self.assertEqual(same["stock"], p["stock"])
        self.assertEqual(same["high"] - p["high"], d)
        self.assertEqual(same["margins"][1], Q(3, 4000) * d)
        extra = d / 500
        q = c[:-1] + (c[-1] + extra,)
        self.assertTrue(all(0 <= y <= x for y, x in zip(q, a, strict=True)))
        better: dict = feed.point(row, q)
        self.assertEqual(better["stock"] - p["stock"], extra)
        self.assertEqual(better["margins"][1], Q("0.0002465") * d)
        self.assertGreater(min(better["margins"]), 0)
        self.assertEqual(_bound(376, *feed.rates(0)), -Q(3, 4000))

    def test_equal_positive_caps_and_both_deadlines(self):
        a = (Q("0.08"), Q(0), Q("0.08"))
        q = tuple(y / 2 for y in a)
        row = dict(c=q, e=Q(0), a=a, due=Q("0.95"), remaining=Q("0.94997"))
        plan = feed.point(row, q)
        answer = inspect(dict(row, status="CUT", clip=plan, ray=plan))
        self.assertEqual(answer["binding"], "both")
        self.assertEqual(answer["form"], "all_reduced")
        self.assertTrue(answer["same"])
        self.assertEqual(answer["n"], 2)
        self.assertEqual(answer["bound"], Q("0.74725"))

    def test_zero_plan_or_stop(self):
        for a in ((), (Q("0.05"),)):
            q = (Q(0),) * len(a)
            row = dict(a=a, c=q, e=Q(0), due=Q(0), remaining=Q(1))
            plan = feed.point(row, q)
            ans = inspect(dict(row, status="CUT" if a else "FULL", clip=plan, ray=plan))
            self.assertEqual(ans["form"], "exit" if a else "empty")
            self.assertEqual(ans["remaining_slack"], 0)
            self.assertEqual(ans["bound"], Q(2997, 4000))
        stop = dict(a=(), c=(), e=Q("0.1"), due=Q(0), remaining=Q(1),
                    status="STOP", clip=None, ray=None)
        self.assertEqual(inspect(stop), dict(status="STOP", n=None, bound=None,
                                             due_slack=None, remaining_slack=None))

    def test_strict_positive_and_minimal_signal(self):
        tiny = Q(1, 10**15)
        a = (tiny, Q(0), Q(1, 20))
        plan = dict(stock=sum(a), high=max(a), cash=1 - sum(a))
        result = certificate(dict(a=a, clip=plan, status="FULL", due=Q(0), remaining=Q(3, 4)))
        self.assertEqual(result["n"], 2)
        self.assertEqual(result["due_slack"], 1 - sum(a) + Q(3, 4) * tiny)
        self.assertIsInstance(result["remaining_slack"], Q)


if __name__ == "__main__":
    unittest.main()
