"""Вымышленные примеры сравнения ошибок и совместных сценариев"""

import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r131 import feed
from r131.results.astra import evaluate


class Errors(unittest.TestCase):
    def test_equal_known_rows_and_missing(self):
        a = np.zeros((2, 3, 3))
        a[1, 0] = 0.1
        a[0, 2] = 100
        x = evaluate.measure(a, (0.0, -0.5, None))
        self.assertIsNotNone(x)
        assert x is not None
        np.testing.assert_allclose(x[0, 0], np.array([.95, .5, .05]) * .5)
        np.testing.assert_allclose(x[0, 1], np.array([.95, .5, .05]) * .6)
        np.testing.assert_array_equal(x[1], np.full((2, 3), 2))
        self.assertIsNone(evaluate.measure(a, (None, None, None)))
        self.assertIsNone(evaluate.average([]))
        with self.assertRaises(ValueError):
            evaluate.measure(a, (0., -1.01, None))

    def test_month_weight_not_row_weight(self):
        a = np.zeros((2, 3, 3))
        scores = [("2010", 1, evaluate.measure(a, (1., None, None))),
                  ("2010", 3, evaluate.measure(a, (0., 0., 0.)))]
        by_month = evaluate.average(scores)
        by_row = evaluate.average(scores, monthly=False)
        assert by_month is not None and by_row is not None
        self.assertEqual(by_month[0, 0, 1], 0.25)
        self.assertEqual(by_row[0, 0, 1], 0.125)
        self.assertEqual(by_month[1, 0, 1], 0.5)
        self.assertEqual(by_row[1, 0, 1], 0.75)

    def test_crossing_and_floor_after_interpolation(self):
        job = {"history": np.linspace(-.9, .8, 40)[:, None]}
        h = feed.historical(job)
        b = np.array([[.2, -1.4, -.4, -.3, -.2, -.1, 0, .1, .2]])
        original = b.copy()
        calc = evaluate.diagnose(job, h, b)
        self.assertEqual((calc["crossed"], calc["adjacent"], calc["clipped"]), (1, 1, 1))
        np.testing.assert_allclose(calc["nodes"][1, 0], [-.4, -.1, .2])
        np.testing.assert_array_equal(b, original)
        self.assertEqual(calc["basket"][1, 1], -1.)
        self.assertNotEqual(calc["basket"][1, 0], feed.scenarios(job, b.clip(-1)).mean())

    def test_basket_uses_synchronous_rows(self):
        matrix = np.array([[.2, -.2], [-.1, .1], [.2, .4]])
        np.testing.assert_allclose(evaluate.basket(matrix), [.1, 0, 0])

    def test_bad_history_stops_only_its_signal(self):
        bad = dict(day=feed.FIRST, end=feed.DAYS[1], keys=(), size=8, good=36, common=36,
                   ready=True)
        other = dict(day=feed.DAYS[1], end=feed.DAYS[2], keys=(), size=5, good=30, common=30,
                     ready=False)
        _, dates, errors = evaluate.freeze([(bad, ()), (other, ())])
        self.assertEqual([r["status"] for r in dates], ["STOP", "INELIGIBLE"])
        self.assertEqual(len(errors), 1)
