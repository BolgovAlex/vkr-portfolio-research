"""Reproducible hand checks for S07.1."""

import unittest

import numpy as np

from tools.s07.allocation import portfolio_gross, portfolio_objective, solve_allocation


class AllocationChecks(unittest.TestCase):
    def test_symmetric_kelly_bet(self):
        result = solve_allocation('kelly', [[1.0], [-1.0]], [.6, .4], max_weight=1)
        self.assertTrue(result.success, result.message)
        self.assertAlmostEqual(result.weights[0], .2, places=7)
        self.assertAlmostEqual(result.cash_weight, .8, places=7)
        self.assertAlmostEqual(result.objective, .6 * np.log(1.2) + .4 * np.log(.8), places=12)

    def test_s01_initial_purchase_with_fees(self):
        adjusted_up, adjusted_down = .30 - .001, -.29 - .001
        kelly = -(adjusted_up + adjusted_down) / (2 * adjusted_up * adjusted_down)
        markowitz = ((adjusted_up + adjusted_down) / 2) / (3 * ((adjusted_up - adjusted_down) / 2) ** 2)
        for method, expected in [('kelly', kelly), ('markowitz', markowitz)]:
            with self.subTest(method=method):
                result = solve_allocation(method, [[.30], [-.29]], [.5, .5], fee_rate=.001)
                self.assertTrue(result.success, result.message)
                self.assertAlmostEqual(result.weights[0], expected, places=7)
                self.assertAlmostEqual(result.fee_fraction, .001 * result.weights[0], places=14)
                self.assertAlmostEqual(result.weights.sum() + result.cash_weight + result.fee_fraction, 1, places=12)

    def test_common_two_asset_objectives_against_independent_grid(self):
        payoffs = np.array([[.62, .53], [-.31, .41], [.17, -.37], [-.27, -.14]])
        probabilities = np.array([.27, .23, .22, .28])
        grid = np.linspace(0, .6, 601)
        weights = np.stack(np.meshgrid(grid, grid), axis=-1).reshape(-1, 2)
        current = np.array([.18, .42])
        fees = .04 * (abs(weights[:, 0] - current[0]) + abs(weights[:, 1] - current[1]))
        cash = 1 - fees - weights[:, 0] - weights[:, 1]
        feasible = ((weights[:, 0] + weights[:, 1] <= .7 * (1 - fees))
                    & (weights[:, 0] <= .55 * (1 - fees)) & (weights[:, 1] <= .55 * (1 - fees)))
        weights, cash = weights[feasible], cash[feasible]
        gross_grid = ((weights[:, 0:1] * (1 + payoffs[:, 0]))
                      + (weights[:, 1:2] * (1 + payoffs[:, 1])) + cash[:, None] * 1.01)
        net_grid = gross_grid - 1
        means = np.sum(net_grid * probabilities, axis=1)
        variances = np.sum((net_grid - means[:, None]) ** 2 * probabilities, axis=1)
        for method, grid_value in [('kelly', (np.log(gross_grid) * probabilities).sum(axis=1).max()),
                                   ('markowitz', (means - 3 / 2 * variances).max())]:
            with self.subTest(method=method):
                result = solve_allocation(method, payoffs, probabilities, current_weights=current,
                                          max_weight=.55, max_risky_weight=.7, cash_return=.01, fee_rate=.04)
                self.assertTrue(result.success, result.message)
                self.assertGreaterEqual(result.objective, grid_value - 1e-10)
                self.assertLess(result.objective - grid_value, 5e-5)
                self.assertLessEqual(result.optimality_gap, 1e-7)
                self.assertAlmostEqual(result.cash_weight + result.fee_fraction + result.weights.sum(), 1, places=12)
                gross = portfolio_gross(payoffs, result.weights, cash_return=.01, current_weights=current, fee_rate=.04)
                manual_gross = result.cash_weight * 1.01 + (1 + payoffs) @ result.weights
                np.testing.assert_allclose(gross, manual_gross, atol=1e-12, rtol=0)
                self.assertAlmostEqual(portfolio_objective(method, manual_gross, probabilities), result.objective)

    def test_zero_variance_with_postfee_caps(self):
        for method in ['kelly', 'markowitz', 'equal']:
            with self.subTest(method=method):
                result = solve_allocation(method, [[.15, .15], [.15, .15]], [.5, .5], max_weight=.1,
                                          max_risky_weight=.2, fee_rate=.01)
                self.assertTrue(result.success, result.message)
                np.testing.assert_allclose(result.weights / (1 - result.fee_fraction), [.1, .1], atol=1e-9, rtol=0)

    def test_zero_cap_mandatory_sale_and_cash_control(self):
        payoffs = [[.2, .2], [.2, .2]]
        for method, expected in [('kelly', .2), ('markowitz', .2), ('equal', .2), ('cash', 0)]:
            with self.subTest(method=method):
                result = solve_allocation(method, payoffs, [.5, .5], max_weight=[0, .25], max_risky_weight=.2,
                                          current_weights=[.4, .3], cash_return=.005, fee_rate=.001)
                self.assertTrue(result.success, result.message)
                self.assertEqual(result.weights[0], 0)
                self.assertAlmostEqual(result.weights[1] / (1 - result.fee_fraction), expected, places=8)
                self.assertAlmostEqual(result.turnover, .7 - result.weights[1], places=12)

    def test_positive_portfolio_gross_at_full_loss_scenario(self):
        for method in ['kelly', 'markowitz', 'equal']:
            with self.subTest(method=method):
                result = solve_allocation(method, [[-1.0], [.6]], [0, 1], max_weight=1, min_gross=.25,
                                          fee_rate=.001)
                self.assertTrue(result.success, result.message)
                self.assertAlmostEqual(result.weights[0], .75 / 1.001, places=8)
                self.assertAlmostEqual(result.min_gross, .25, places=9)

    def test_impossible_floor_and_invalid_input(self):
        for method in ['kelly', 'markowitz', 'equal', 'cash']:
            with self.subTest(method=method):
                result = solve_allocation(method, [[-.2]], [1.0], max_weight=1, min_gross=1.1)
                self.assertFalse(result.success)
                self.assertEqual(result.status, 'infeasible')
                self.assertIsNone(result.weights)
                self.assertTrue(result.message)

        for payoffs, probabilities in [([[-1.01]], [1]), ([[np.nan]], [1]), ([[0]], [0.75])]:
            with self.subTest(payoffs=payoffs, probabilities=probabilities):
                result = solve_allocation('kelly', payoffs, probabilities)
                self.assertFalse(result.success)
                self.assertEqual(result.status, 'invalid_input')
                self.assertIsNone(result.weights)


if __name__ == '__main__':
    unittest.main()
