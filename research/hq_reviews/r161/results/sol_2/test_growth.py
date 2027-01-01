from math import log, log1p
import unittest

import numpy as np

from api import BLOCKS, UnknownClose, feed, growth
from disclosure import MIN_MONTHS, Release, traces
from run import _assessment, _closed, _historical_bounds, _overall, _vectors, block_indices


def trial(ready=True, status="NO"):
    fee = .001
    budget, sales = (.1, .2) if ready else (0, .4)
    a = 1 - fee * (budget + sales)
    values = {"U": (.05, .05), "H": (.065, .035), "B": (.035, .065),
              "XH": (.04, .06), "XB": (.02, .08), "C": (.06, .04)}
    p = values if ready else dict.fromkeys(feed.RULES, ())
    actual = (.3, -.2) if ready else ()
    return dict(
        ready=ready, status=status, A=a, a=fee, b=fee, budget=budget, sales=sales,
        rho_pct=0, slip_bp=0, caps=(.1, .1) if ready else (), hold=(0, 0) if ready else (),
        p=p, x=p, actual=actual, net={k: log(a + feed.old.change(x, actual)) for k, x in p.items()},
    )


class GrowthTest(unittest.TestCase):
    def test_calendar_keeps_conflicts_and_common_cash_exits(self):
        changed = trial()
        rows = (changed,) * 7 + (trial(ready=False, status="YES"),) * 263
        result = growth(rows)
        self.assertEqual(set(result), {"U", "XH"})
        expected = {"U": 7 / 270 * log((changed["A"] + .010) / (changed["A"] + .005)),
                    "XH": 7 / 270 * log((changed["A"] + .010) / changed["A"])}
        for key, item in result.items():
            self.assertEqual(item["changed"], 7)
            self.assertEqual(item["signs"], dict(positive=7, negative=0, zero=263))
            for block in BLOCKS:
                estimate = item["intervals"][str(block)]
                self.assertEqual(estimate["n"], 270)
                self.assertAlmostEqual(estimate["mean"], expected[key], places=14)
                self.assertEqual(estimate["support"][0], 7)
        self.assertLess(_closed(rows[-1])["net"]["C"], 0)

    def test_log_correction_uses_capital_after_common_expenses(self):
        row = trial()
        result = _closed(row)
        y_c, y_u = .010 / row["A"], .005 / row["A"]
        expected = log1p(y_c) - log1p(y_u)
        simple = result["simple"]["C"] - result["simple"]["U"]
        correction = result["correction"]["C"] - result["correction"]["U"]
        self.assertAlmostEqual(simple, y_c - y_u, places=14)
        self.assertLess(correction, 0)
        self.assertAlmostEqual(simple + correction, expected, places=14)

    def test_missing_outcome_cannot_turn_into_a_zero(self):
        row = trial()
        row["net"]["C"] = None
        with self.assertRaises(UnknownClose):
            growth((row,) + (trial(False),) * 269)

    def test_advantage_and_equivalence_have_distinct_thresholds(self):
        d = feed.DELTA
        close = _assessment(dict(mean=0.0, low=-d / 2, high=d / 2))
        edge = _assessment(dict(mean=0.0, low=-d, high=d / 2))
        up = _assessment(dict(mean=d, low=d / 2, high=d * 2))
        self.assertEqual((close, edge, up), ("CLOSE", "INCONCLUSIVE", "ADVANTAGE"))
        self.assertEqual(_overall(close, close), "CLOSE")
        self.assertEqual(_overall(close, up), "INCONCLUSIVE")
        self.assertEqual(_overall(close, "UNKNOWN"), "UNKNOWN")


class DisclosureTest(unittest.TestCase):
    def test_bridge_via_r154_would_reveal_four_months(self):
        old = np.arange(1, 81, dtype=float) / 1000
        new_u = np.sin(np.arange(80)) / 500
        new_xh = new_u - old
        new_xh[[3, 10, 29, 59]] += .002
        release = Release(80, prior=(old,), bridges=(old,))
        self.assertTrue(release.allow(new_u))
        self.assertFalse(release.allow(new_xh))
        self.assertTrue(release.allow(new_u - old))

    def test_copies_in_bootstrap_retain_the_number_of_origin_months(self):
        values = np.zeros(270)
        values[:3] = [.04, -.03, .02]
        estimate = feed.interval(values, 6)
        weights = tuple(traces(values, block_indices(270, 6), estimate))
        self.assertLess(max(estimate["support"]), MIN_MONTHS)
        self.assertFalse(Release(270).allow(values, *weights))

    def test_published_hindsight_bounds_are_protected_without_new_orders(self):
        row = trial()
        row["p"]["C"] = (.08, .02)
        row["net"]["C"] = log(row["A"] + feed.old.change(row["p"]["C"], row["actual"]))
        rows = (row,) * 8
        net = _vectors(rows)["net"]
        audit = _historical_bounds(rows, net)
        self.assertTrue(audit(np.zeros(len(rows))))
        flat = (trial(False),) * 8
        self.assertFalse(_historical_bounds(flat, _vectors(flat)["net"])(np.zeros(len(flat))))


if __name__ == "__main__":
    unittest.main()
