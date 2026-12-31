import json
from math import fsum, log, log1p
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from api import _pairs, feed, growth
from disclosure import MIN_MONTHS, Release, traces
from run import _assessment, _counts, _joint, _money, summarize, write


PLANS = dict(U=(.05, .05), H=(.1, 0), B=(0, .1))


def observed(returns=(), sales=0.0, plans=None):
    if plans is None:
        plans = PLANS if returns else {key: () for key in feed.RULES}
    budget = fsum(plans["U"])
    fee = feed.FEE_BP / 10_000
    a = 1 - fee * (budget + sales)
    growths = {key: feed.change(p, returns) / a for key, p in plans.items()}
    return dict(
        a=fee, b=fee, A=a, budget=budget, sales=sales, cash=budget * (1 + fee),
        slip_bp=0, rho_pct=0, p=plans, x=plans, actual=returns, ready=bool(returns),
        hold=(0.0,) * len(returns), caps=(.1,) * len(returns), total=.1 * len(returns),
        y=growths, net={k: log(a) + log1p(y) for k, y in growths.items()},
    )


class GrowthTest(unittest.TestCase):
    def test_exact_contrasts_include_common_cash_months(self):
        active = observed((.01, .07))
        rows = (active,) * 7 + (observed(sales=.2),) * 263
        a = active["A"]
        terminal = {"B": a + .007, "H": a + .001, "U": a + .004}
        observed_result = growth(rows)
        self.assertEqual(set(observed_result), {"B_H", "B_U", "H_U"})
        for key, branch in observed_result.items():
            left, right = key.split("_")
            expected = 7 / 270 * log(terminal[left] / terminal[right])
            self.assertEqual(set(branch), {"mean", "low", "high", "changed"})
            self.assertAlmostEqual(branch["mean"], expected, places=14)
            self.assertEqual(branch["changed"], 7)
            self.assertLessEqual(branch["low"], branch["mean"])
            self.assertGreaterEqual(branch["high"], branch["mean"])

    def test_different_purchases_can_have_equal_realized_outcomes(self):
        rows = (observed((.02, .02)),)
        for _, _, values, changed in _pairs(rows):
            self.assertEqual(_counts(values, changed), dict(changed=1, up=0, down=0, tie=1))
        self.assertEqual(_counts((feed.EPS, -feed.EPS, 2 * feed.EPS), (True, True, False)),
                         dict(changed=2, up=0, down=0, tie=2))

    def test_cost_of_common_cash_exit_and_overspending(self):
        row = observed(sales=.4)
        for value in _money(row).values():
            self.assertAlmostEqual(value, .0004)
        unfunded = observed((.1, .2))
        unfunded["cash"] = .01
        with self.assertRaises(ValueError):
            _money(unfunded)

    def test_benefit_requires_both_controls_and_strict_bounds(self):
        d = feed.DELTA
        wins = _assessment(dict(mean=d, low=d / 2, high=2 * d), True)
        near = _assessment(dict(mean=0, low=-d / 2, high=d / 2), True)
        edge = _assessment(dict(mean=0, low=-d / 2, high=d), True)
        self.assertEqual(wins, "ADVANTAGE")
        self.assertEqual(near, "CLOSE")
        self.assertEqual(edge, "NOT_ESTABLISHED")
        self.assertEqual(_joint(wins, near), "NOT_ESTABLISHED")
        self.assertEqual(_joint(wins, "UNKNOWN"), "UNKNOWN")
        self.assertEqual(_joint(wins, wins), "CONFIRMED")

    def test_public_pipeline_keeps_rare_comparisons_masked(self):
        uniform = dict.fromkeys(feed.RULES, PLANS["U"])
        rows = tuple(
            dict(observed((.01, .07), plans=None if i < 3 else uniform) if i < 205 else observed(sales=.2),
                 day=day, end=end)
            for i, (day, end) in enumerate(zip(feed.DAYS[:-1], feed.DAYS[1:], strict=True))
        )
        result = summarize(rows)
        for item in result["comparisons"].values():
            self.assertEqual(item["changed"], 3)
            self.assertEqual(item["assessment"], "UNKNOWN")
            self.assertIsNone(item["mean_log_bp"])
        with TemporaryDirectory() as root:
            out = Path(root)
            write(out, result)
            self.assertEqual(json.loads((out / "summary.json").read_text()), result)
            self.assertIn("UNKNOWN", (out / "comparisons.csv").read_text())


class DisclosureTest(unittest.TestCase):
    def test_inferred_four_month_remainder_is_suppressed(self):
        old = np.arange(1, 81, dtype=float) / 1000
        second = np.sin(np.arange(80)) / 500
        almost_sum = old + second
        almost_sum[[3, 10, 29, 59]] += .002
        release = Release(80, prior=(old,))
        self.assertFalse(release.allow(second, almost_sum))
        self.assertTrue(release.allow(second))
        self.assertTrue(release.allow(old + second))

    def test_resampling_does_not_add_source_months(self):
        values = np.zeros(270)
        values[:3] = [.04, -.03, .02]
        estimate = feed.interval(values, 6)
        evidence = tuple(traces(values, feed.block_indices(270, 6), estimate))
        self.assertLess(max(estimate["support"]), MIN_MONTHS)
        self.assertFalse(Release(270).allow(*evidence))


if __name__ == "__main__":
    unittest.main()
