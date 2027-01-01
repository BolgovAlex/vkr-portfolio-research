from math import log
import unittest
from unittest.mock import patch

import numpy as np

from api import UnknownClose, feed, growth
from disclosure import OracleSupport, Release, fixed_repeats, traces
from run import _assessment, _cost_references, _overall


def trial(d, alpha, fixed, past, a, b):
    fractions = dict(joint=alpha, fixed=fixed, past=past)
    return dict(
        d=d, alpha=alpha, a=a, b=b, lambdas=fractions,
        turn={key: .02 + value * d for key, value in fractions.items()},
        net={key: log(a + value * (b - a)) for key, value in fractions.items()},
    )


def experiment():
    return (trial(.2, 0, .75, .5, 1, 2), trial(.6, 1, .75, .5, 1, 1.5)) * 135


class GrowthTest(unittest.TestCase):
    def test_exact_point_and_turnover_signs(self):
        rows = experiment()
        result = growth(rows)
        expected = (log(1 / 1.75) + log(1.5 / 1.375)) / 2
        self.assertEqual(set(result), {"fixed", "past", "signs"})
        for block in (6, 3, 12):
            self.assertEqual(result["fixed"][str(block)]["n"], 270)
            self.assertAlmostEqual(result["fixed"][str(block)]["mean"], expected, places=14)
        self.assertEqual(result["signs"], {
            "more": {"better": 135, "worse": 0, "equal": 0},
            "less": {"better": 0, "worse": 135, "equal": 0},
            "same": {"better": 0, "worse": 0, "equal": 0},
        })

    def test_interpolates_capital_instead_of_logs(self):
        row = trial(.2, .5, .5, .5, 1, 2)
        self.assertEqual(row["net"]["joint"], log(1.5))
        self.assertNotEqual(row["net"]["joint"], log(2) / 2)
        row["net"]["joint"] = log(2) / 2
        with self.assertRaises(ValueError):
            growth((row,) * 270)

    def test_refits_fixed_share_with_month_multiplicities(self):
        rows = experiment()
        # Во втором повторе месяцы 0 и 1 входят 90 и 180 раз
        indices = np.array([[0] * 270, [0] * 90 + [1] * 180])
        with patch.object(feed, "block_indices", return_value=indices):
            fixed = feed.resample_fixed(rows, 6)
        repeats = fixed_repeats(rows, indices)
        self.assertTrue(np.all(repeats[0] == 0))
        second_share = 180 * .6 / (90 * .2 + 180 * .6)
        expected = (90 * log(1 / (1 + second_share))
                    + 180 * log(1.5 / (1 + second_share / 2))) / 270
        self.assertAlmostEqual(repeats[1].mean(), expected, places=14)
        frozen = np.mean([rows[j]["net"]["joint"] - rows[j]["net"]["fixed"] for j in indices[1]])
        self.assertNotAlmostEqual(repeats[1].mean(), frozen, places=10)
        self.assertEqual(len(tuple(traces(repeats, indices, fixed))), 2)

    def test_empty_variable_budget_and_missing_close(self):
        common = trial(0, .2, .2, .2, .999, .999)
        result = growth((common,) * 270)
        self.assertEqual(result["fixed"]["6"]["mean"], 0)
        self.assertEqual(result["signs"]["same"]["equal"], 270)
        broken = dict(common, b=None)
        with self.assertRaises(UnknownClose):
            growth((common,) * 269 + (broken,))

    def test_equivalence_is_strict_and_differs_from_inconclusive(self):
        d = feed.DELTA
        close = _assessment(dict(mean=0.0, low=-d / 2, high=d / 2))
        edge = _assessment(dict(mean=0.0, low=-d, high=d / 2))
        self.assertEqual(close, "CLOSE")
        self.assertEqual(edge, "INCONCLUSIVE")
        self.assertEqual(_overall(close, edge), "INCONCLUSIVE")
        self.assertEqual(_overall(close, close), "CLOSE")
        self.assertEqual(_overall(close, "UNKNOWN"), "UNKNOWN")


class DisclosureTest(unittest.TestCase):
    def test_complement_of_prior_public_values_cannot_isolate_four_months(self):
        first = np.arange(1, 81, dtype=float) / 1000
        second = np.sin(np.arange(80)) / 500
        almost_sum = first + second
        almost_sum[[3, 10, 29, 59]] += .002
        release = Release(80, prior=(first, second))
        self.assertFalse(release.allow(almost_sum))
        self.assertTrue(release.allow(first + second))

    def test_variable_cost_traces_use_the_shared_package(self):
        old, moved = (.04, .04), (.05, .03)
        sample = dict(c=old, e=0.0, t=feed.RATE)
        up = dict(sample, weights=dict(joint=moved, fixed=old))
        down = dict(sample, weights=dict(joint=old, fixed=moved))
        low, high, width = _cost_references((up, down) * 135)
        self.assertAlmostEqual(low.sum(), -.0009 * .02 * 27)
        self.assertAlmostEqual(high.sum(), .0009 * .02 * 27)
        self.assertEqual(np.count_nonzero(width), 54)

    def test_full_endpoint_cannot_match_oracle_at_the_smaller_budget(self):
        rows = (trial(.1, .2, .2, .2, 1, 1.1),) * 12
        guard = OracleSupport(rows)
        full = np.full(len(rows), log(1.1))
        self.assertGreaterEqual(guard.lower_bound(full), 5)
        self.assertEqual(guard.lower_bound(guard.fixed), 0)

    def test_oracle_support_bound_uses_common_derivative(self):
        rows = tuple(trial(.1, .5, .5, .5, 1, 1 + .02 * k) for k in range(1, 12))
        check = OracleSupport(rows)
        self.assertGreaterEqual(check.lower_bound(check.fixed), 5)
        identical = OracleSupport((rows[0],) * len(rows))
        self.assertEqual(identical.lower_bound(identical.fixed), 0)


if __name__ == "__main__":
    unittest.main()
