"""Синтетические проверки, без последующих исходов и решения на архиве"""

from math import inf, log1p, nextafter
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r161 import feed
from r161.results.astra.api import agreement
from r161.results.astra.run import _details


D = feed.DELTA
YES = (0.0, 0.0)
NO = (1.5 * D, 1.5 * D)
AMBIGUOUS = (D, nextafter(D, inf))


def _row(bound, u=NO, h=NO, b=NO, *, choice=True):
    return dict(bound=bound, choice=choice, status=feed.classify(bound),
                regrets=dict(U=u, XH=h, XB=b))


class AgreementTests(unittest.TestCase):
    def test_calendar_and_joint_rejections(self):
        rows = [
            _row(YES, YES, YES, YES, choice=False),
            _row(YES, YES, YES, NO),
            _row(YES, NO, NO, YES),
            _row(YES, NO, NO, NO),
            _row(YES, YES, NO, NO),
            _row(YES, NO, AMBIGUOUS, NO),
            _row(AMBIGUOUS),
            _row(NO),
        ]
        result = agreement(iter(rows))
        self.assertEqual(result["choice"], 7)
        self.assertEqual(result["all_status"], dict(YES=6, NO=1, UNKNOWN=1))
        self.assertEqual(result["choice_status"], dict(YES=5, NO=1, UNKNOWN=1))
        self.assertEqual(result["neither"], 2)
        self.assertEqual(result["candidates"]["XH"], dict(YES=1, NO=5, UNKNOWN=1))
        self.assertEqual(result["candidates"]["U"], dict(YES=2, NO=5, UNKNOWN=0))
        cross = _details(rows, result)["compatible"]
        self.assertEqual(cross["NO"], dict(YES=1, NO=1, UNKNOWN=1))
        self.assertEqual(cross["YES"]["NO"], 1)

    def test_strict_endpoints_and_double_threshold(self):
        twice = 2 * D
        above = nextafter(twice, inf)
        rows = [_row((D, D), (D, D)), _row(AMBIGUOUS)]
        for low in (twice, above):
            gap = (low, above)
            rows.append(_row(gap, gap, gap, gap))
        result = agreement(rows)
        self.assertEqual(result["choice_status"], dict(YES=1, NO=2, UNKNOWN=1))
        self.assertEqual(result["double_fail"], 1)
        self.assertEqual(result["neither"], 1)

    def test_no_choice_and_bad_interval(self):
        r = agreement([_row(YES, YES, YES, YES, choice=False)])
        self.assertEqual(r["choice"], 0)
        self.assertEqual(r["choice_status"], dict(YES=0, NO=0, UNKNOWN=0))
        self.assertTrue(all(v == r["choice_status"] for v in r["candidates"].values()))
        with self.assertRaises(ValueError):
            agreement([dict(bound=(D, 0.0), choice=True)])

    def test_negative_price_of_required_total(self):
        # На последнем уровне две равные предельные оценки
        s: dict = dict(caps=(0.03, 0.04, 0.06), budget=0.07)
        v = np.array([-0.1, -0.4, -0.4])
        p = np.array([0.01, 0.03, 0.03])
        price = -0.4
        dual = price * s["budget"] + sum(d * max(0, score - price)
                                          for score, d in zip(v, s["caps"], strict=True))
        self.assertAlmostEqual(dual, -0.019)
        self.assertAlmostEqual(dual, feed.gap(s, p, v) + float(v @ p))
        self.assertAlmostEqual(feed.gap(s, p, v), feed.gap(s, p, v + 1))

    def test_two_purchases_need_interior_solution(self):
        # Обе заявки по отдельности вмещают бюджет, после нормировки A = 1
        a, b, budget = 0.001, 0.00055, 0.05
        s = dict(ready=True, A=1.0, budget=budget, caps=(budget, budget),
                 hold=(0.0, 0.0), total=2 * budget,
                 paths=dict(H=np.array([[a / budget, 0.0]]),
                            B=np.array([[0.0, b / budget]])))
        peaks = (log1p(a), log1p(b))
        limits = [(v, v) for v in peaks]

        def at(t):
            return np.array([t * budget, (1 - t) * budget])

        def loss(t):
            return max(peaks[0] - log1p(a * t), peaks[1] - log1p(b * (1 - t)))

        t = a * (1 + b) / (a + b + 2 * a * b)
        exact = loss(t)
        self.assertAlmostEqual(10000 * exact, 3.546499481, places=8)
        self.assertLess(exact, D)
        y = at(t)
        low, high, weight = feed.bounds(s, y, limits)
        self.assertLessEqual(low, exact)
        self.assertLessEqual(exact, high)
        self.assertLessEqual(high - low, feed.WIDTH)
        self.assertAlmostEqual(weight, 1 - t, places=12)
        # Только концы по весу дают слабую нижнюю границу
        for model, peak in zip(("H", "B"), peaks, strict=True):
            f, v = feed.criterion(s, model, y)
            self.assertLess(peak - f - feed.gap(s, y, v), 0)
        regrets = {}
        for label, x in (("XH", 1.0), ("XB", 0.0), ("U", 0.5)):
            self.assertGreater(loss(x), D)
            regrets[label] = (loss(x), loss(x))
        result = agreement([dict(choice=True, bound=(low, high), regrets=regrets)])
        self.assertEqual(result["choice_status"]["YES"], 1)
        self.assertEqual(result["neither"], 1)
        self.assertEqual(result["candidates"]["U"]["NO"], 1)
