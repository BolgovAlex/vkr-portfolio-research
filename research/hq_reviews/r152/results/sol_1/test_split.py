from math import fsum, log
import unittest

import numpy as np

from api import feed, split
from disclosure import interval_evidence, safe_group
from run import read_basket


def observation(h, b, observed, basket="E", weight=0.8):
    return dict(
        ready=True, w={basket: (weight,)},
        stats={basket: {"H": h, "B": b}}, y={basket: observed},
    )


class SplitTests(unittest.TestCase):
    def test_both_orders_sum_to_paired_score(self):
        lh, lb, jh, jb, outcome = feed.loss(0.10), feed.loss(-0.15), 0.006, 0.014, 0.07
        h, b = dict(mu=0.10, v=lh + jh), dict(mu=-0.15, v=lb + jb)
        l = feed.loss(outcome)

        def loss(v):
            return log(v) + l / v

        first = loss(lb + jh) - loss(lh + jh)
        second = loss(lb + jb) - loss(lh + jb)
        measured = split((observation(h, b, outcome),))
        self.assertAlmostEqual(measured["mean_part"], (first + second) / 2)
        self.assertAlmostEqual(sum(measured.values()), loss(lb + jb) - loss(lh + jh))

    def test_zero_hybrid_stops_with_positive_endpoints(self):
        h, b = dict(mu=0.2, v=feed.loss(0.2)), dict(mu=0.0, v=0.02)
        row = observation(h, b, 0)
        vectors, coverage = read_basket((row,), "E")
        self.assertEqual(coverage["status"], "OK")
        self.assertIsNotNone(vectors["score"][0])
        self.assertIsNone(split((row,)))

    def test_zero_forecast_differs_from_cash(self):
        h, b = dict(mu=0.0, v=0.0), dict(mu=0.0, v=0.0)
        rows = (observation(h, b, 0, "H", 0), observation(h, b, 0.1, "H"))
        _, summary = read_basket(rows, "H")
        self.assertEqual(summary, dict(
            active_months=1, cash_on_active_calendar=1,
            zero_forecasts={"H": 1, "B": 1}, blocked_months=1, status="STOP",
        ))

    def test_percentile_interpolation_keeps_weighted_months(self):
        indices = np.array([[0, 1, 1], [0, 2, 2]])
        low, high = interval_evidence([1.0, None, 4.0], indices)
        self.assertAlmostEqual(fsum(low), 1.05)
        self.assertAlmostEqual(fsum(high), 2.95)
        self.assertEqual(low[1], 0)
        self.assertGreater(low[2], 0)

    def test_linear_recovery_from_four_months(self):
        n = 32
        regular = np.arange(n) / n
        sparse = np.zeros(n)
        sparse[[0, 5, 12, 31]] = 1
        self.assertFalse(safe_group([regular], [2 * regular + sparse]))
        self.assertTrue(safe_group([regular], [np.ones(n)]))


if __name__ == "__main__":
    unittest.main()
