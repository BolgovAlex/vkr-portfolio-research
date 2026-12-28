"""Independent statistical/structural checks for generation and risk estimates."""

import json
import unittest

import numpy as np
from scipy.stats import binom, binomtest

from annual_risk.generation import synthetic_joint_paths, stationary_bootstrap_paths
from annual_risk.risk import (
    choose_candidate,
    empirical_var,
    exceedance_upper_bound,
    quantile_interval,
    summarize_risk,
)


class JointGenerationTests(unittest.TestCase):
    def test_shared_bootstrap_rows_preserve_exact_dependence(self):
        first = np.exp(np.linspace(-0.025, 0.025, 51))
        history = np.column_stack([first, first**2])
        batch = stationary_bootstrap_paths(history, 200, 126, 10, 81)
        np.testing.assert_array_equal(batch.paths, history[batch.indices])
        np.testing.assert_allclose(batch.paths[:, :, 1], batch.paths[:, :, 0]**2,
                                   rtol=1e-15, atol=0)
        correlation = np.corrcoef(np.log(batch.paths).reshape(-1, 2).T)[0, 1]
        self.assertAlmostEqual(correlation, 1.0, places=12)

    def test_circular_continuation_and_no_independent_asset_resampling(self):
        history = np.array([[0.9, 0.7], [1.1, 1.3], [1.02, 0.99]])
        batch = stationary_bootstrap_paths(history, 3, 20, 1e15, 15)
        expected = (batch.indices[:, :-1] + 1) % len(history)
        np.testing.assert_array_equal(batch.indices[:, 1:], expected)

    def test_synthetic_covariance_and_reproducibility(self):
        covariance = np.array([[0.0001, 0.00014], [0.00014, 0.0004]])
        paths = synthetic_joint_paths(300, 200, [0, 0], covariance, 912)
        repeated = synthetic_joint_paths(300, 200, [0, 0], covariance, 912)
        np.testing.assert_array_equal(paths, repeated)
        logs = np.log(paths).reshape(-1, 2)
        self.assertAlmostEqual(np.corrcoef(logs.T)[0, 1], 0.7, delta=0.015)
        np.testing.assert_allclose(np.cov(logs.T), covariance, rtol=0.035, atol=0)

    def test_spawned_selection_and_validation_streams_are_distinct(self):
        first, second = np.random.SeedSequence(920).spawn(2)
        a = synthetic_joint_paths(10, 20, [0], [[0.001]], first)
        b = synthetic_joint_paths(10, 20, [0], [[0.001]], second)
        self.assertFalse(np.array_equal(a, b))

    def test_invalid_generator_inputs(self):
        with self.assertRaises(ValueError):
            synthetic_joint_paths(1, 2, [0, 0], [[1, 2], [2, 1]], 4)
        with self.assertRaises(ValueError):
            synthetic_joint_paths(1.5, 2, [0], [[1]], 4)
        with self.assertRaises(ValueError):
            stationary_bootstrap_paths([[0, 1]], 2, 3, 2, 4)
        with self.assertRaises(ValueError):
            stationary_bootstrap_paths([[1, 1]], 2, 3, 0.5, 4)


class RiskInferenceTests(unittest.TestCase):
    def test_empirical_var_is_inverse_cdf_without_interpolation(self):
        self.assertEqual(empirical_var([1, 2, 4, 8], 0.75), 4)
        self.assertEqual(empirical_var([1, 2, 4, 8], 0.751), 8)
        self.assertEqual(empirical_var([-5, -5, -5], 0.9), -5)

    def test_exact_order_statistic_coverage(self):
        # For a continuous distribution, the rank coverage can be computed
        # exactly from Binom(n,alpha), without a flaky Monte Carlo assertion.
        for n in [1, 10, 100, 1000]:
            for alpha in [0.1, 0.5, 0.9, 0.99]:
                for confidence in [0.8, 0.95]:
                    tail = (1 - confidence) / 2
                    lo = int(binom.ppf(tail, n, alpha))
                    hi = int(binom.ppf(1 - tail, n, alpha)) + 1
                    coverage = binom.cdf(hi - 1, n, alpha) - binom.cdf(lo - 1, n, alpha)
                    self.assertGreaterEqual(coverage + 1e-12, confidence)
                    values = np.arange(1, n + 1, dtype=float)
                    bound_lo, bound_hi = quantile_interval(values, alpha, confidence)
                    self.assertEqual(bound_lo, float(lo) if lo else -np.inf)
                    self.assertEqual(bound_hi, float(hi) if hi <= n else np.inf)

    def test_small_sample_interval_keeps_unbounded_endpoints(self):
        lo, hi = quantile_interval([7], 0.95, 0.95)
        self.assertEqual(lo, -np.inf)
        self.assertEqual(hi, np.inf)
        report = summarize_risk([7], 0.95, 10, 0.95).to_dict()
        self.assertEqual(report["quantile_ci_high"], "+infinity")
        json.dumps(report, allow_nan=False)

    def test_upper_bound_matches_independent_scipy_exact_implementation(self):
        for n in [1, 10, 100]:
            for k in sorted({0, n // 2, n}):
                bound = exceedance_upper_bound(k, n, 0.95)
                expected = binomtest(k, n, alternative="less").proportion_ci(
                    confidence_level=0.95, method="exact"
                ).high
                self.assertAlmostEqual(bound, expected, places=10)
        # Analytic zero-exceedance bound: solve (1-p)^n = 1-confidence.
        self.assertAlmostEqual(exceedance_upper_bound(0, 100, 0.95),
                               1 - 0.05**(1 / 100), places=12)

    def test_strict_loss_limit_and_no_false_confirmation_from_tiny_sample(self):
        report = summarize_risk([0, 10, 10, 11], 0.9, 10, 0.95)
        self.assertEqual(report.exceedances, 1)
        self.assertEqual(report.exceedance_rate, 0.25)
        self.assertFalse(summarize_risk(np.zeros(10), 0.95, 10, 0.95).model_limit_confirmed)
        self.assertTrue(summarize_risk(np.zeros(100), 0.95, 10, 0.95).model_limit_confirmed)

    def test_choice_checks_nonmonotone_grid_and_can_return_none(self):
        grid = {0.0: np.array([0]), 0.25: np.array([20]),
                0.5: np.array([4]), 1.0: np.array([15])}
        self.assertEqual(choose_candidate(grid, 0.95, 10), 0.5)
        self.assertIsNone(choose_candidate({0.5: [20], 1.0: [15]}, 0.95, 10))

    def test_invalid_risk_inputs(self):
        for values in ([], [[1, 2]], [np.nan], [np.inf]):
            with self.assertRaises(ValueError):
                summarize_risk(values, 0.9, 10, 0.95)
        for alpha in (0, 1, np.nan):
            with self.assertRaises(ValueError):
                empirical_var([1], alpha)
        with self.assertRaises(ValueError):
            exceedance_upper_bound(2, 1, 0.95)
        with self.assertRaises(ValueError):
            summarize_risk([1], 0.9, -1, 0.95)


if __name__ == "__main__":
    unittest.main()
