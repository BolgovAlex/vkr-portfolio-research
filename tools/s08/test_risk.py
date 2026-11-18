"""Hand checks for the S08 risk estimates and validation decision."""

import json
from math import comb, inf, nextafter
import unittest
from unittest.mock import patch

import numpy as np

from tools.s08.risk import (
    RiskConfig,
    SimulationBatch,
    empirical_var,
    expected_shortfall,
    quantile_bounds,
    run_grid,
    summarize_paths,
)


class RiskMetricsChecks(unittest.TestCase):
    def test_empirical_quantile_sign_and_cdf_jump(self):
        self.assertEqual(empirical_var([-15, -30, -20], 0.5), -20)
        self.assertEqual(empirical_var([5, 2, 3, 0], 0.75), 3)
        self.assertEqual(empirical_var(range(10), 0.9), 8)
        self.assertEqual(empirical_var([1, 2, 3], 1 / 3), 1)
        self.assertEqual(empirical_var([1, 2, 3], nextafter(1 / 3, 1)), 2)

    def test_expected_shortfall_takes_only_required_mass_at_tied_quantile(self):
        losses = [-10, 2, 2, 2, 10]
        self.assertEqual(empirical_var(losses, 0.5), 2)
        self.assertAlmostEqual(expected_shortfall(losses, 0.5), (10 + 1.5 * 2) / 2.5)
        self.assertAlmostEqual(expected_shortfall([1, 2, 3, 4], 0.5), 3.5)
        self.assertAlmostEqual(expected_shortfall([-30, -20, -10], 0.5), (-10 - 10) / 1.5)
        self.assertEqual(expected_shortfall([2, 2, 2], 0.99), 2)

    def test_binomial_upper_rank_against_direct_sum(self):
        alpha = 0.75
        confidence = 0.9
        n = 20
        values = list(range(1, n + 1))
        probabilities = [comb(n, k) * alpha**k * (1 - alpha)**(n - k) for k in range(n + 1)]
        one_sided_order = next(k for k in range(1, n + 2) if sum(probabilities[:k]) >= confidence)
        upper_order = next(k for k in range(1, n + 2) if sum(probabilities[:k]) >= (1 + confidence) / 2)
        lower_order = max(k for k in range(n + 1) if sum(probabilities[k:]) >= (1 + confidence) / 2)
        bounds = quantile_bounds(values, alpha, confidence)
        self.assertEqual(bounds.upper_one_sided, one_sided_order)
        self.assertEqual(bounds.upper, upper_order)
        self.assertEqual(bounds.lower, lower_order)
        self.assertEqual(bounds.width, upper_order - lower_order)

    def test_sample_size_for_finite_upper_at_95_percent(self):
        self.assertEqual(quantile_bounds(range(58), 0.95, 0.95).upper_one_sided, inf)
        bounds = quantile_bounds(range(59), 0.95, 0.95)
        self.assertEqual(bounds.upper_one_sided, 58)
        self.assertEqual(bounds.upper, inf)

    def test_terminal_loss_drawdown_and_floor_touch_are_distinct(self):
        summary = summarize_paths(
            [[100, 90, 105], [100, 125, 100], [100, 95, 90], [100, 100, 115]],
            RiskConfig(100, 2, 0.75, 10),
        )
        self.assertEqual(summary.empirical_var, 0)
        self.assertEqual(summary.expected_shortfall, 10)
        self.assertEqual(summary.terminal_exceedances, 0)
        self.assertAlmostEqual(summary.mean_max_drawdown, (0.1 + 0.2 + 0.1) / 4)
        self.assertAlmostEqual(summary.worst_max_drawdown, 0.2)
        self.assertEqual(summary.floor_touches, 2)
        self.assertEqual(summary.floor_touch_rate, 0.5)
        self.assertEqual(summary.to_dict()["quantile_ci_width"], "+infinity")
        json.dumps(summary.to_dict(), allow_nan=False)

    def test_risk_config_and_path_guards(self):
        fields = dict(capital=100, horizon_sessions=2, alpha=0.75, loss_limit=10)
        for change in [
            dict(capital=0), dict(capital=True), dict(capital=float("nan")),
            dict(horizon_sessions=True), dict(horizon_sessions=2.0), dict(horizon_sessions=0),
            dict(alpha=1), dict(alpha=0), dict(loss_limit=-1), dict(confidence=1),
            dict(capital_floor=inf),
        ]:
            with self.subTest(change=change):
                with self.assertRaises(ValueError):
                    RiskConfig(**(fields | change))
        config = RiskConfig(**fields)
        for paths in [[], [[100, 90]], [[100, 90, -1]], [[100, 90, inf]], [[101, 90, 100]]]:
            with self.subTest(paths=paths):
                with self.assertRaises(ValueError):
                    summarize_paths(paths, config)


class GridChecks(unittest.TestCase):
    config = RiskConfig(100, 1, 0.9, 10)
    args = dict(selection_seed=10, validation_seed=20, selection_paths=40, validation_paths=80)

    @staticmethod
    def paths(loss, count):
        return np.tile([100, 100 - loss], (count, 1))

    def test_largest_eligible_fraction_is_frozen_and_validated_once(self):
        calls = []

        def simulate(fraction, seed, count):
            calls.append((fraction, seed, count))
            return self.paths({0.0: 0, 0.25: 11, 0.5: 9, 0.75: 10, 1.0: 12}[fraction], count)

        grid = (0.25, 0.75, 1.0, 0.0, 0.5)
        result = run_grid(self.config, grid, simulate, **self.args)
        self.assertEqual(result.status, "confirmed")
        self.assertEqual(result.selected_fraction, 0.75)
        self.assertEqual(calls, [(f, 10, 40) for f in grid] + [(0.75, 20, 80)])
        self.assertEqual(result.validation_run.summary.quantile_upper_one_sided, 10)
        self.assertEqual(result.validation_run.summary.quantile_ci_width, 0)
        json.dumps(result.to_dict(), allow_nan=False)

    def test_failed_validation_does_not_reuse_the_same_sample(self):
        calls = []

        def simulate(fraction, seed, count):
            calls.append((fraction, seed))
            paths = self.paths(0, count)
            if seed == 20:
                paths[:7, -1] = 80
            return paths

        result = run_grid(self.config, [0, 0.75], simulate, **self.args)
        self.assertEqual(result.status, "validation_not_confirmed")
        self.assertEqual(result.selected_fraction, 0.75)
        self.assertEqual(result.validation_run.summary.empirical_var, 0)
        self.assertEqual(result.validation_run.summary.quantile_upper_one_sided, 20)
        self.assertEqual(calls, [(0, 10), (0.75, 10), (0.75, 20)])

    def test_no_candidate_on_completed_grid(self):
        result = run_grid(self.config, [0.2, 0.9], lambda f, s, n: self.paths(15, n), **self.args)
        self.assertEqual(result.status, "no_grid_candidate")
        self.assertIsNone(result.selected_fraction)
        self.assertIsNone(result.validation_run)

    def test_selection_failure_and_incomplete_paths_block_confirmation(self):
        def simulate(fraction, seed, count):
            if fraction == 0.25:
                paths = list(self.paths(0, count - 1))
                paths[2] = [100]
                paths[3] = None
                return SimulationBatch(paths, {3: "optimizer failed"})
            return self.paths(0, count)

        result = run_grid(self.config, [0.25, 0.5], simulate, **self.args)
        self.assertEqual(result.status, "calculation_error")
        self.assertIsNone(result.selected_fraction)
        failed = result.selection_runs[0]
        self.assertEqual(failed.n_completed, 37)
        self.assertIn("every session", failed.path_failures[2])
        self.assertEqual(failed.path_failures[3], "optimizer failed")
        self.assertEqual(failed.path_failures[39], "path missing from batch")
        self.assertIsNone(failed.summary)
        self.assertEqual(result.selection_runs[1].n_completed, 40)
        self.assertIsNone(result.validation_run)

    def test_validation_failure_cannot_pass(self):
        def simulate(fraction, seed, count):
            if seed == 20:
                raise RuntimeError("settlement failed")
            return self.paths(1, count)

        result = run_grid(self.config, [0.75], simulate, **self.args)
        self.assertEqual(result.status, "calculation_error")
        self.assertEqual(result.validation_run.batch_error, "RuntimeError: settlement failed")
        self.assertEqual(result.validation_run.n_completed, 0)
        self.assertIsNone(result.validation_run.summary)

    def test_underpowered_validation_cannot_pass(self):
        result = run_grid(
            self.config, [0.75], lambda f, s, n: self.paths(0, n),
            **(self.args | {"validation_paths": 2}),
        )
        self.assertEqual(result.status, "validation_not_confirmed")
        self.assertEqual(result.validation_run.summary.quantile_upper_one_sided, inf)

    def test_exceeding_time_budget_cannot_pass(self):
        elapsed = 0

        def simulate(fraction, seed, count):
            nonlocal elapsed
            elapsed += 0.75
            return self.paths(1, count)

        with patch("tools.s08.risk.monotonic", side_effect=lambda: elapsed):
            result = run_grid(self.config, [0.5], simulate, time_budget_seconds=1, **self.args)
        self.assertEqual(result.status, "time_budget_exceeded")
        self.assertEqual(result.elapsed_seconds, 1.5)
        self.assertEqual(result.validation_run.summary.quantile_upper_one_sided, 1)

    def test_grid_guards(self):
        simulate = lambda f, s, n: self.paths(0, n)
        for change in [
            dict(validation_seed=10), dict(validation_seed=-1), dict(selection_paths=0),
            dict(validation_paths=2.5), dict(time_budget_seconds=0), dict(time_budget_seconds=inf),
        ]:
            with self.subTest(change=change):
                with self.assertRaises(ValueError):
                    run_grid(self.config, [0], simulate, **(self.args | change))
        for grid in [[], [0.5, 0.5], [True], [-0.1], [1.1]]:
            with self.subTest(grid=grid):
                with self.assertRaises(ValueError):
                    run_grid(self.config, grid, simulate, **self.args)


if __name__ == "__main__":
    unittest.main()
