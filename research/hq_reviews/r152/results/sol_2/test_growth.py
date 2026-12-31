from math import log
import unittest
from unittest.mock import patch

import numpy as np

from api import CONTROLS, _monthly, feed, growth
from release import Release
from run import _decision, _screen, publish


def example(ready, b="HALF", h="HALF"):
    return {
        "ready": ready,
        "choice": {"H": h, "B": b},
        "points": {"E": {"A": 0.9985 if ready else 0.999}, "HALF": {"A": 0.9995 if ready else 0.999}},
        "y": {"E": 0.0004 if ready else 0.0, "HALF": 0.0002 if ready else 0.0},
    }


class GrowthTest(unittest.TestCase):
    def test_signed_growth_uses_all_calendar_months(self):
        switch = example(True, b="E")
        rows = (switch,) * 7 + (example(False),) * (270 - 7)
        expected = 7 / 270 * log((0.9985 * 1.0004) / (0.9995 * 1.0002))
        stated = growth(rows)
        self.assertEqual(set(stated), {"mean", "low", "high", "switches", "exposure", "cost"})
        self.assertEqual(stated["switches"], 7)
        self.assertAlmostEqual(stated["mean"], expected, places=14)
        self.assertAlmostEqual(stated["exposure"] + stated["cost"], expected, places=14)
        self.assertGreater(stated["exposure"], 0)
        self.assertLess(stated["mean"], 0)
        self.assertLessEqual(stated["low"], stated["mean"])
        self.assertGreaterEqual(stated["high"], stated["mean"])

    def test_cash_exit_cost_cancels_for_every_control(self):
        cash = example(False)
        self.assertEqual(tuple(_monthly(cash)), CONTROLS)
        for effect in _monthly(cash).values():
            self.assertEqual(effect, dict(total=0.0, exposure=0.0, cost=0.0, switched=False))
        cash["y"]["E"] = .001
        with self.assertRaises(ValueError):
            _monthly(cash)

    def test_half_and_e_comparisons_are_distinct(self):
        self.assertGreater(_monthly(example(True))["E"]["total"], 0)
        self.assertFalse(_monthly(example(True))["HALF"]["switched"])
        self.assertEqual(_monthly(example(True, b="E"))["E"]["total"], 0)
        self.assertLess(_monthly(example(True, b="E"))["HALF"]["total"], 0)

    def test_forecast_swap_leaves_the_mean_unchanged(self):
        points = {k: {"A": 1.0} for k in feed.SIZES}
        stats = {
            "E": {"H": {"mu": 0.009, "v": 0.005}, "B": {"mu": 10.0, "v": 0.009}},
            "HALF": {"H": {"mu": 0.0045, "v": 0.001}, "B": {"mu": -10.0, "v": 0.001}},
        }
        self.assertEqual(feed.choose(stats, points, "H"), "E")
        self.assertEqual(feed.choose(stats, points, "B"), "HALF")

    def test_practical_threshold_includes_the_point_but_excludes_interval_edges(self):
        d = feed.DELTA
        self.assertEqual(_decision(dict(mean=d, low=d / 2, high=2 * d), 1, 1, 1, 5), "B_ADVANTAGE")
        self.assertEqual(_decision(dict(mean=-d, low=-2 * d, high=-d / 2), 1, 1, 1, 5), "CONTROL_ADVANTAGE")
        self.assertEqual(_decision(dict(mean=0, low=-d, high=d / 2), 1, 1, 1, 5), "INCONCLUSIVE")
        self.assertEqual(_decision(dict(mean=0, low=-d / 2, high=d / 2), 1, 1, 1, 5), "PRACTICALLY_CLOSE")
        self.assertEqual(_decision({}, None, None, None, 5), "UNKNOWN")


class DisclosureTest(unittest.TestCase):
    def test_subtraction_and_combinations_of_totals(self):
        n = 80
        first = np.arange(1, n + 1, dtype=float) / 1000
        second = np.sin(np.arange(n)) / 500
        almost_sum = first + second
        almost_sum[[3, 10, 29, 59]] += .002
        release = Release(n, range(n), known=(np.ones(n),))
        self.assertTrue(release.allow(first))
        self.assertTrue(release.allow(second))
        self.assertFalse(release.allow(almost_sum))
        almost_first = first.copy()
        almost_first[15] += .003
        self.assertFalse(_screen(almost_first, (first,)))

    def test_public_report_keeps_only_counts_for_three_switches(self):
        rows = (example(True, h="E"),) * 3 + (example(False),) * (270 - 3)
        table = {"E": {"E": 0, "HALF": 3}, "HALF": {"E": 0, "HALF": 0}}
        with patch("run._rate_vectors", return_value=()):
            report = publish(rows, [_monthly(row) for row in rows], table)
        main = report["comparisons"]["H"]
        self.assertEqual(main["switches"], 3)
        self.assertEqual(main["assessment"], "UNKNOWN")
        self.assertTrue(all(main[k] is None for k in ("mean_log_bp", "exposure_log_bp", "cost_log_bp")))
        self.assertEqual(set(main["intervals"]), {"3", "6", "12"})
        self.assertTrue(all(v is None for limits in main["intervals"].values() for v in limits.values()))

    def test_bootstrap_weight_cannot_create_new_source_months(self):
        source = np.zeros(80)
        source[:4] = [.002, .003, -.004, .005]
        weighted = np.repeat(.002, 80)
        self.assertFalse(Release(80, range(80)).allow(weighted, origin=source))
        self.assertFalse(Release(80, range(80)).allow(weighted, origin=np.zeros(80)))


if __name__ == "__main__":
    unittest.main()
