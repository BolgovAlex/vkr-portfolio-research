"""Авторские проверки общего допуска на вымышленных состояниях"""

from dataclasses import replace
from fractions import Fraction
from math import log1p, prod
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r160 import feed
from r160.results.astra import api


X, Y = (1,) + (0,) * 8, (0, 1) + (0,) * 7
Z = feed.ZERO


class Choice(unittest.TestCase):
    def test_start_cheaper_than_either_optimum(self):
        s = feed.cases()[0]
        r = api.choose(s)
        self.assertEqual((r["status"], r["feasible"], r["within"]), ("PLAN", 19673, 91))
        self.assertEqual(r["minimax"], r["b"])
        self.assertEqual(r["q"], (2, 2, 2, 2, 0, 0, 0, 0, 0))
        self.assertEqual(r["turn"], 3800 * feed.USD)
        self.assertAlmostEqual(r["delta_bp"], 0.051345, places=6)
        for key in ("h", "b"):
            opt = feed.order(s, r[key])
            plan = feed.order(s, r["q"])
            self.assertTrue(plan.ok and opt.ok)
            self.assertLess(plan.turn, opt.turn)
            peak = prod(feed.wealth(s, opt, key.upper()))
            achieved = prod(feed.wealth(s, plan, key.upper()))
            self.assertLessEqual(200 * peak, 201 * achieved)
            self.assertAlmostEqual(r[f"loss_{key}_bp"],
                                   log1p((peak - achieved) / achieved) * 10000 / 12)

    def test_conflict_independent_mixture_certificate(self):
        s = next(s for s in feed.cases() if s.name == "conflict")
        r = api.choose(s)
        self.assertEqual((r["status"], r["within"], r["feasible"]), ("CONFLICT", 0, 19673))
        self.assertEqual(r["minimax"], (0, 0, 0, 1, 0, 0, 0, 0, 1))
        self.assertIsNone(r["q"])
        for field in ("turn", "loss_h_bp", "loss_b_bp"):
            self.assertIsNone(r[field])
        self.assertAlmostEqual(r["delta_bp"], 211.342135, places=6)
        # В смеси среднее каждого выпуска нулевое, а деньги достижимы
        self.assertTrue(all(sum(col) == 0 for col in zip(*s.H, *s.B, strict=True)))
        self.assertTrue(feed.order(s, Z).ok)
        self.assertEqual(s.qty, Z)
        peaks = []
        ratios = []
        for m in ("H", "B"):
            point = feed.order(s, r[m.lower()])
            witness = feed.order(s, r["minimax"])
            self.assertTrue(point.ok and witness.ok)
            peaks.append(prod(feed.wealth(s, point, m)))
            ratios.append(Fraction(peaks[-1], prod(feed.wealth(s, witness, m))))
        self.assertGreater(prod(peaks) * 200**2, s.nav**24 * 201**2)
        self.assertEqual(Fraction(*r["ratio"]), max(ratios))

    def test_only_third_point_passes_at_equality(self):
        k = 200**11
        points = [api._Point(X, 1, 201*k, 199*k), api._Point(Y, 1, 199*k, 201*k),
                  api._Point(Z, 0, 200*k, 200*k)]
        r = api._select(points)
        self.assertEqual((r["h"], r["b"], r["minimax"], r["q"]), (X, Y, Z, Z))
        self.assertEqual((r["status"], r["within"], r["ratio"]), ("PLAN", 1, (201, 200)))
        self.assertGreater(200**2, 199 * 201)
        # Одну единицу в целом произведении теряет сравнение через float
        points[0] = points[0]._replace(h=201*k + 1)
        self.assertEqual((201*k + 1) / (200*k), 201 / 200)
        other = api._select(points)
        self.assertEqual((other["status"], other["within"]), ("CONFLICT", 0))
        self.assertEqual(other["minimax"], Z)
        self.assertIsNone(other["q"])

    def test_ties_and_distinct_priorities(self):
        points = [api._Point(X, 2, 201, 201), api._Point(Y, 2, 201, 201),
                  api._Point(Z, 0, 200, 200)]
        r = api._select(points)
        self.assertEqual((r["h"], r["b"], r["minimax"], r["q"]), (Y, Y, Y, Z))
        self.assertEqual((r["ratio"], r["turn"], r["within"]), ((1, 1), 0, 3))
        points[-1] = points[-1]._replace(turn=2)
        self.assertEqual(api._select(points)["q"], Y)
        points[0] = points[0]._replace(turn=1)
        r = api._select(points)
        self.assertEqual((r["h"], r["b"], r["minimax"], r["q"]), (X, X, X, X))

    def test_pending_sale_cannot_pay_for_buys(self):
        rotate, delayed = feed.cases()[1:3]
        self.assertEqual(rotate.nav, delayed.nav)
        self.assertEqual(rotate.cash - delayed.cash, 3780 * feed.USD)
        early, late = api.choose(rotate), api.choose(delayed)
        self.assertEqual((early["within"], late["within"]), (6, 3))
        unaffordable = feed.order(delayed, early["q"])
        self.assertEqual(unaffordable.debit, 1_417_831_415_000)
        self.assertFalse(unaffordable.ok)
        self.assertLess(unaffordable.free, 0)
        self.assertGreater(unaffordable.free + unaffordable.credit, 0)
        self.assertTrue(feed.order(delayed, late["q"]).ok)
        self.assertEqual(late["turn"], 3295 * feed.USD)

    def test_empty_unknown_and_stop_are_distinct(self):
        r = api._select([])
        self.assertEqual((r["status"], r["feasible"], r["within"]), ("EMPTY", 0, 0))
        self.assertIsNone(r["ratio"])
        self.assertIsNone(r["q"])
        s = feed.cases()[0]
        with self.assertRaisesRegex(ValueError, "UNKNOWN"):
            api.choose(replace(s, H=None))
        with self.assertRaisesRegex(ValueError, "STOP размер"):
            api.choose(replace(s, cash=100_000 * feed.USD))
        with self.assertRaisesRegex(ValueError, "STOP"):
            api.choose(replace(s, qty=(False,) * feed.N))
