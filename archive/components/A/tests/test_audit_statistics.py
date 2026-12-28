"""A6 internal-audit regressions for statistical boundary behavior.

These tests check mathematical/behavioral contracts, including independently
enumerated quantile coverage. They are not an external validation of market risk.
"""

import math
import unittest

import numpy as np

from annual_risk.generation import stationary_bootstrap_paths, synthetic_joint_paths
from annual_risk.risk import empirical_var, quantile_interval


class CovarianceValidationAuditTests(unittest.TestCase):
    def test_invalid_covariance_does_not_become_valid_when_scaled_down(self):
        invalid = (
            np.array([[-1.0]]),
            np.array([[1.0, 2.0], [2.0, 1.0]]),
        )
        for covariance in invalid:
            for scale in (1.0, 1e-6, 1e-13, 1e-30):
                with self.subTest(matrix=covariance.tolist(), scale=scale):
                    with self.assertRaises(ValueError):
                        synthetic_joint_paths(
                            2, 3, np.zeros(len(covariance)), scale * covariance, 42,
                        )

    def test_relative_asymmetry_is_rejected_even_at_tiny_scale(self):
        # The symmetric part is strictly positive definite: failure must not
        # depend on detecting an indefinite symmetric part instead.
        asymmetric = np.array([[1.0, 0.0], [1.0, 1.0]])
        for scale in (1.0, 1e-16, 1e-30):
            with self.subTest(scale=scale):
                with self.assertRaises(ValueError):
                    synthetic_joint_paths(2, 3, [0.0, 0.0], scale * asymmetric, 42)

    def test_zero_covariance_is_deterministic(self):
        mean = np.array([0.01, -0.02])
        paths = synthetic_joint_paths(3, 4, mean, np.zeros((2, 2)), 42)
        expected = np.broadcast_to(np.exp(mean), paths.shape)
        np.testing.assert_array_equal(paths, expected)

    def test_valid_singular_covariance_is_allowed_at_very_small_scales(self):
        rank_one = np.array([[1.0, 2.0], [2.0, 4.0]])
        for scale in (1e-4, 1e-12, 1e-24, 1e-200):
            with self.subTest(scale=scale):
                paths = synthetic_joint_paths(3, 4, [0.0, 0.0], scale * rank_one, 42)
                self.assertEqual(paths.shape, (3, 4, 2))
                self.assertTrue(np.all(np.isfinite(paths)))
                self.assertTrue(np.all(paths > 0))
                # For the tiniest valid scales exp(log_return) can round to 1;
                # nonzero measured sample variance is not a sensible contract.


class StatisticalBoundaryAuditTests(unittest.TestCase):
    def test_generalized_inverse_distinguishes_cdf_step_from_next_float(self):
        # Probability convention is the floating empirical CDF count/n.
        # In particular the ordinary decimal alpha=.9 gives rank 9 for n=10.
        for n, boundary_rank in ((3, 1), (7, 3), (9, 1), (10, 9), (100, 35)):
            losses = np.arange(1, n + 1, dtype=float)
            alpha = boundary_rank / n
            with self.subTest(n=n, alpha=alpha):
                self.assertEqual(empirical_var(losses, alpha), float(boundary_rank))
                self.assertEqual(
                    empirical_var(losses, np.nextafter(alpha, 1.0)),
                    float(boundary_rank + 1),
                )

        # Direct CDF enumeration independently checks the defining condition
        # with repeated and negative values; it does not reproduce rank math.
        losses = np.array([-7.0, -7.0, 2.0, 2.0, 10.0, 20.0, 20.0])
        support = np.unique(losses)
        for base in (2 / 7, 4 / 7, 5 / 7, 0.9):
            for alpha in (base, np.nextafter(base, 1.0)):
                expected = next(
                    value for value in support
                    if np.count_nonzero(losses <= value) / len(losses) >= alpha
                )
                with self.subTest(alpha=alpha, repeated_values=True):
                    self.assertEqual(empirical_var(losses, alpha), expected)

    def test_quantile_interval_covers_atoms_by_exact_sample_enumeration(self):
        # All possible histograms, weighted by their exact multinomial masses.
        # Population CDF boundaries are .25 and .75; no binomial-rank formula
        # is reused to calculate the expected coverage.
        support = np.array([-5.0, 10.0, 25.0])
        probabilities = (0.25, 0.5, 0.25)
        n = 7
        for alpha, population_quantile in ((0.25, -5.0), (0.75, 10.0), (0.9, 25.0)):
            for confidence in (0.8, 0.95):
                coverage = 0.0
                total_probability = 0.0
                for n0 in range(n + 1):
                    for n1 in range(n - n0 + 1):
                        n2 = n - n0 - n1
                        multiplicity = math.comb(n, n0) * math.comb(n - n0, n1)
                        probability = (
                            multiplicity * probabilities[0] ** n0
                            * probabilities[1] ** n1 * probabilities[2] ** n2
                        )
                        losses = np.repeat(support, (n0, n1, n2))
                        low, high = quantile_interval(losses, alpha, confidence)
                        total_probability += probability
                        if low <= population_quantile <= high:
                            coverage += probability
                with self.subTest(alpha=alpha, confidence=confidence):
                    self.assertAlmostEqual(total_probability, 1.0, places=14)
                    self.assertGreaterEqual(coverage + 1e-14, confidence)

    def test_extreme_quantile_probabilities_keep_required_infinite_bound(self):
        self.assertEqual(quantile_interval([7.0], 1e-12, 0.95), (-np.inf, 7.0))
        self.assertEqual(quantile_interval([7.0], 1.0 - 1e-12, 0.95), (7.0, np.inf))


class BootstrapTemporalAuditTests(unittest.TestCase):
    def test_restart_attenuates_circular_lag_covariance(self):
        # A controlled finite library with known zero mean. Preserve the whole
        # multivariate row, but do not claim exact temporal-law preservation.
        x = 0.01 * np.array([-3.0, -1.0, 1.0, 3.0])
        history = np.exp(np.column_stack((x, 2 * x)))
        n_paths = 20_000
        mean_block_length = 2.0
        restart_probability = 1.0 / mean_block_length
        batch = stationary_bootstrap_paths(history, n_paths, 2, mean_block_length, 731)
        logs = np.log(batch.paths[:, :, 0])
        observed = float(np.mean(logs[:, 0] * logs[:, 1]))
        circular_products = x * np.roll(x, -1)
        circular_covariance = float(np.mean(circular_products))
        expected = (1.0 - restart_probability) * circular_covariance

        # Six sampling standard errors from the known mixture second moment.
        # This is a small, repeatable distributional check (40,000 rows), not a
        # performance test or a precise equality claim about an MC sample.
        second_moment = (
            (1.0 - restart_probability) * float(np.mean(circular_products ** 2))
            + restart_probability * float(np.mean(x ** 2)) ** 2
        )
        standard_error = math.sqrt((second_moment - expected ** 2) / n_paths)
        tolerance = 6.0 * standard_error
        self.assertAlmostEqual(observed, expected, delta=tolerance)
        self.assertGreater(abs(observed - circular_covariance), tolerance)


if __name__ == "__main__":
    unittest.main()
