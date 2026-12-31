from math import log, log1p
import unittest

import numpy as np

from api import _transition, feed, growth
from disclosure import MIN_MONTHS, Release, traces
from run import _direction, _growth_assessment, _joint


def month(ready, a_v, a_e, y_v=0.0, y_e=0.0):
    return dict(ready=ready, points={"V": {"A": a_v}, "E": {"A": a_e}}, y={"V": y_v, "E": y_e})


class GrowthTest(unittest.TestCase):
    def test_calendar_mean_and_decomposition_against_portfolio_multipliers(self):
        a_v, a_e, y_v, y_e = .999, .9996, -.04, -.06
        active = month(True, a_v, a_e, y_v, y_e)
        cash = month(False, .9996, .9996)
        result = growth((active,) * 205 + (cash,) * 65)
        scale = 205 / 270
        v, e = a_v * (1 + y_v), a_e * (1 + y_e)
        self.assertEqual(set(result), {"mean", "low", "high", "simple", "correction", "cost", "downside"})
        self.assertAlmostEqual(result["mean"], scale * log(v / e), places=14)
        self.assertAlmostEqual(result["simple"], scale * (y_v - y_e), places=14)
        self.assertAlmostEqual(result["correction"], scale * ((y_e - log1p(y_e)) - (y_v - log1p(y_v))),
                               places=14)
        self.assertAlmostEqual(result["cost"], scale * log(a_v / a_e), places=14)
        self.assertAlmostEqual(result["downside"], scale * (e - v), places=14)
        self.assertLessEqual(result["low"], result["mean"])
        self.assertGreaterEqual(result["high"], result["mean"])

    def test_common_cash_exit_is_a_loss_with_zero_contrast(self):
        result = _transition(month(False, .9996, .9996))
        self.assertAlmostEqual(result["downside_v"], .0004)
        self.assertAlmostEqual(result["downside_e"], .0004)
        self.assertAlmostEqual(result["log_v"], log(.9996))
        for key in ("net", "downside", "simple", "correction", "cost"):
            self.assertEqual(result[key], 0)
        with self.assertRaises(ValueError):
            _transition(month(False, .9996, .9995))

    def test_ruin_stops_instead_of_reporting_a_zero(self):
        with self.assertRaises(ValueError):
            _transition(month(True, .999, .999, -1.0, 0.0))
        with self.assertRaises(ValueError):
            _transition(month(True, 0.0, .999))

    def test_noninferiority_is_a_separate_strict_threshold(self):
        delta = feed.DELTA
        at_edge = dict(mean=0.0, low=-delta, high=delta)
        self.assertEqual(_growth_assessment(at_edge, True), ("NOT_ESTABLISHED", "NOT_ESTABLISHED"))
        inside = dict(mean=0.0, low=-delta / 2, high=delta)
        self.assertEqual(_growth_assessment(inside, True), ("NOT_ESTABLISHED", "CONFIRMED"))
        self.assertEqual(_growth_assessment(dict(mean=delta, low=delta / 2, high=2 * delta), True),
                         ("ADVANTAGE", "CONFIRMED"))
        self.assertEqual(_joint(_direction(dict(low=-2.0, high=-1.0), True), "CONFIRMED"), "CONFIRMED")
        self.assertEqual(_joint(_direction(dict(low=-2.0, high=0), True), "CONFIRMED"), "NOT_ESTABLISHED")
        self.assertEqual(_growth_assessment(inside, False), ("UNKNOWN", "UNKNOWN"))


class DisclosureTest(unittest.TestCase):
    def test_recoverable_cash_remainder_of_four_months_is_suppressed(self):
        first = 0.002 + np.arange(80) / 1000
        second = np.sin(np.arange(80)) / 500
        almost_sum = first + second
        almost_sum[[3, 10, 29, 59]] += .002
        release = Release(80, neighboring=(first,))
        self.assertFalse(release.allow((second, almost_sum)))
        self.assertTrue(release.allow((second,)))
        self.assertTrue(release.allow((first + second,)))

    def test_repeated_draws_do_not_create_more_origin_months(self):
        values = tuple([.04, -.03, .02] + [None] * 40 + [0.0] * 227)
        indices = feed.block_indices(270, 6)
        estimate = feed.interval(values, 6)
        evidence = tuple(traces(values, indices, estimate))
        self.assertLess(max(estimate["support"]), MIN_MONTHS)
        self.assertFalse(Release(270).allow(evidence))


if __name__ == "__main__":
    unittest.main()
