import sys
import unittest
from math import fsum, log1p
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.optimize import OptimizeResult

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r131.results.sol_1 import api


class SolverTests(unittest.TestCase):
    def assert_certified(self, result):
        self.assertEqual(set(result), {"x", "turnover", "fee", "objective", "gap", "iterations"})
        self.assertIsInstance(result["x"], tuple)
        self.assertIsInstance(result["iterations"], int)
        self.assertLessEqual(result["gap"], api.GAP_TOL)
        self.assertGreaterEqual(result["gap"], 0)
        self.assertLessEqual(api.budget_violation(result["x"], result["fee"]), api.FEAS_TOL)
        self.assertAlmostEqual(result["fee"], api.FEE * result["turnover"], places=15)

    def test_exit_is_charged_at_post_fee_name_cap(self):
        for criterion in ("LOG", "MV"):
            with self.subTest(criterion=criterion):
                result = api.solve([[0.08], [0.12]], (0.03,), 0.21, criterion)
                expected = 0.1 * (1 - 0.0003 * (0.21 - 0.03)) / (1 + 0.1 * 0.0003)
                self.assert_certified(result)
                self.assertAlmostEqual(result["x"][0], expected, places=10)
                self.assertAlmostEqual(result["turnover"], (expected - 0.03) + 0.21, places=10)
                self.assertAlmostEqual(0.1 * (1 - result["fee"]), expected, places=12)

    def test_unchanged_prices_reward_retention(self):
        previous = (0.07, 0.035, 0.02)
        for criterion in ("LOG", "MV"):
            with self.subTest(criterion=criterion):
                result = api.solve(np.zeros((3, 3)), previous, 0.14, criterion)
                self.assert_certified(result)
                np.testing.assert_allclose(result["x"], previous, atol=1e-10, rtol=0)
                self.assertAlmostEqual(result["turnover"], 0.14, places=11)
                expected = -0.14 * api.FEE
                self.assertAlmostEqual(
                    result["objective"], log1p(expected) if criterion == "LOG" else expected,
                    places=13,
                )

    def test_drift_above_cap_requires_sales(self):
        for criterion in ("LOG", "MV"):
            with self.subTest(criterion=criterion):
                result = api.solve([[0], [0]], (0.126,), 0.0, criterion)
                expected = 0.1 * (1 - 0.0003 * 0.126) / (1 - 0.1 * 0.0003)
                self.assert_certified(result)
                self.assertAlmostEqual(result["x"][0], expected, places=10)
                self.assertAlmostEqual(result["turnover"], 0.126 - expected, places=10)

    def test_total_and_individual_bounds_are_active(self):
        returns = np.linspace(0.12, 0.04, 10)
        matrix = np.tile(returns, (3, 1))
        for criterion in ("LOG", "MV"):
            with self.subTest(criterion=criterion):
                result = api.solve(matrix, (0.0,) * 10, 0.0, criterion)
                self.assert_certified(result)
                expected = 0.8 / (1 + 0.8 * 0.0003)
                self.assertAlmostEqual(fsum(result["x"]), expected, places=10)
                for target in result["x"][:8]:
                    self.assertAlmostEqual(target, expected / 8, places=10)
                self.assertLess(max(result["x"][8:]), 1e-10)
                bound = api.objective_at(matrix, api.equal_target((0.0,) * 10, 0.0), (0.0,) * 10, 0.0, criterion)
                self.assertLess(bound, result["objective"])

    def test_population_variance_and_repeated_rows(self):
        data = np.array([[-0.20], [-0.20], [0.215]])
        x = (0.08,)
        returns = [-0.20, -0.20, 0.215]
        mean = fsum(returns) / len(returns)
        variance = fsum((r - mean) ** 2 for r in returns) / len(returns)
        actual = api.objective_at(data, x, (0.0,), 0.0, "MV")
        self.assertAlmostEqual(actual, (mean - 0.0003) * x[0] - 1.5 * variance * x[0] ** 2, places=14)
        # Смещаем все сценарии одинаково, чтобы получить внутренний оптимум MV
        data += 0.072
        mean += 0.072
        expected = (mean - 0.0003) / (3 * variance)
        for criterion in ("LOG", "MV"):
            with self.subTest(criterion=criterion):
                original = api.solve(data, (0.0,), 0.0, criterion)
                replicated = api.solve(np.repeat(data, 3, axis=0), (0.0,), 0.0, criterion)
                self.assert_certified(original)
                self.assert_certified(replicated)
                self.assertAlmostEqual(original["x"][0], replicated["x"][0], places=9)
                self.assertAlmostEqual(original["objective"], replicated["objective"], places=14)
                if criterion == "MV":
                    self.assertAlmostEqual(original["x"][0], expected, places=9)

    def test_gradients_on_synthetic_scenarios(self):
        values = np.array([[-0.11, 0.04], [0.15, -0.1], [0.07, 0.03]])
        mean = values.mean(axis=0)
        z = np.array([0.06, 0.07, 0.01, 0.04])
        delta = 1e-5
        for criterion in ("LOG", "MV"):
            def value_grad(point):
                return api._value_grad(values, values - mean, mean, point, 0.07, criterion)
            for column, step in enumerate(np.eye(4) * delta):
                expected = (value_grad(z + step)[0] - value_grad(z - step)[0]) / (2 * delta)
                self.assertAlmostEqual(value_grad(z)[1][column], expected, places=8)

    def test_dual_ceiling_includes_box_residual(self):
        rows = np.array([[1.0, 1.0]])
        rhs = np.array([0.7])
        top = np.array([0.4, 0.6])
        gradient = np.array([1.0, -0.5])
        reference = np.array([0.2, 0.0])
        true_maximum = 0.2
        # Невязанный остаток 0,7 первого столбца дает еще 0,28 к границе
        poor_dual = api._dual_ceiling(gradient, rows, rhs, top, reference, np.array([0.3]))
        self.assertGreaterEqual(poor_dual, true_maximum)
        self.assertAlmostEqual(poor_dual, 0.29, places=10)
        self.assertAlmostEqual(api._certificate(gradient, rows, rhs, top, reference), true_maximum, places=10)

    def test_certificate_bounds_independent_analytic_mv_improvement(self):
        data = np.array([[-0.045], [0.055]])
        prior = (0.0,)
        reference = np.array([0.03, 0.03])
        mean = data.mean(axis=0)
        value, gradient = api._value_grad(data, data - mean, mean, reference, 0.0, "MV")
        cap = 0.1 / (1 + 0.1 * 0.0003)
        exact_improvement = (0.005 - 0.0003) * cap - 1.5 * 0.05 ** 2 * cap ** 2 - value
        certificate = api._certificate(gradient, *api._geometry(np.array(prior), 0.0), reference)
        self.assertGreater(certificate, exact_improvement)
        self.assertAlmostEqual(certificate, (cap - 0.03) * (0.0047 - 3 * 0.05 ** 2 * 0.03), places=10)

    def test_numerical_negative_zero_and_small_positive(self):
        with patch.object(api, "minimize", return_value=OptimizeResult(
            x=np.array([-5e-12, 3e-13, 0.02, 0.02]), success=True, nit=2,
        )):
            result = api.solve([[-0.04, -0.08]], (0.0, 0.0), 0.0, "LOG")
        self.assert_certified(result)
        self.assertEqual(result["x"], (0.0, 3e-13))
        self.assertEqual(result["turnover"], 3e-13)

    def test_rejects_bad_inputs_or_uncertified_fit(self):
        for matrix, c, e, criterion in (
            ([[float("nan")]], (0.0,), 0.0, "LOG"),
            ([[-1.001]], (0.0,), 0.0, "LOG"),
            ([[0.01]], (0.0, 0.0), 0.0, "MV"),
            ([[0.01]], (0.5,), 0.6, "MV"),
            ([[0.01]], (0.0,), 0.0, "E"),
        ):
            with self.subTest(c=c, e=e, criterion=criterion), self.assertRaises(ValueError):
                api.solve(matrix, c, e, criterion)
        with patch.object(api, "minimize", return_value=OptimizeResult(
            x=np.zeros(2), success=False, status=9, nit=1000,
        )), self.assertRaisesRegex(api.SolveError, "SLSQP_STATUS_9"):
            api.solve([[0.01]], (0.0,), 0.0, "MV")
        with patch.object(api, "minimize", return_value=OptimizeResult(
            x=np.zeros(2), success=True, nit=1,
        )), self.assertRaisesRegex(api.SolveError, "GAP_ABOVE_TOLERANCE"):
            api.solve([[0.01]], (0.0,), 0.0, "MV")


if __name__ == "__main__":
    unittest.main()
