"""Accounting and information-flow controls with analytically known answers.

Small steps in these fixtures are artificial decision intervals, not a claim
that the research strategy trades daily. The production demo uses 21 steps.
"""

import unittest

import numpy as np

from annual_risk.contracts import TargetWeights
from annual_risk.engine import SimulationConfig, simulate_path
from annual_risk.policies import BuyAndHold, CashOnly
from annual_risk.risk import empirical_var


class ConstantWeights:
    """Test policy: rebalance to fixed weights at every supplied decision."""

    def __init__(self, weights):
        self.weights = tuple(weights)

    def decide(self, observation):
        return TargetWeights(self.weights)


class PreviousWinner:
    """Test policy depending on only the last fully revealed return row."""

    def decide(self, observation):
        if len(observation.history_gross) == 0:
            return TargetWeights((0.5, 0.5))
        winner = int(np.argmax(observation.history_gross[-1]))
        return TargetWeights(tuple(float(i == winner) for i in range(2)))


class ControlCases(unittest.TestCase):
    def run_path(self, gross, factory, fraction=1.0, fee=0.0, every=1,
                 warmup=None):
        return simulate_path(
            np.asarray(gross, dtype=float),
            config=SimulationConfig(
                initial_capital=1000.0,
                risky_fraction=fraction,
                fee_rate=fee,
                rebalance_every=every,
                initial_price=100.0,
            ),
            strategy_factory=factory,
            warmup_gross=warmup,
            record_trace=True,
        )

    def test_01_cash_only_is_constant_and_loss_is_zero(self):
        gross = [[0.3, 2.0], [1.4, 0.5], [0.1, 3.0]]
        result = self.run_path(gross, CashOnly)
        self.assertAlmostEqual(result.terminal_wealth, 1000.0, places=10)
        self.assertAlmostEqual(result.loss, 0.0, places=10)
        self.assertAlmostEqual(empirical_var([result.loss] * 5, 0.9), 0.0, places=10)
        self.assertEqual(result.total_fees, 0.0)
        for snapshot in result.snapshots:
            self.assertAlmostEqual(snapshot.wealth, 1000.0, places=10)

    def test_02_known_deterministic_loss_keeps_original_reference(self):
        result = self.run_path([[0.8], [1.0]], lambda: BuyAndHold((1.0,)))
        self.assertAlmostEqual(result.terminal_wealth, 800.0, places=9)
        self.assertAlmostEqual(result.loss, 200.0, places=9)
        self.assertAlmostEqual(empirical_var([result.loss] * 5, 0.9), 200.0, places=9)
        self.assertAlmostEqual(result.initial_capital, 1000.0, places=9)

    def test_03_purchase_and_terminal_sale_both_pay_exact_fees(self):
        # Post-purchase holding = C/(1+k); terminal cash = C*(1-k)/(1+k).
        result = self.run_path([[1.0], [1.0]],
                               lambda: BuyAndHold((1.0,)), fee=0.01)
        bought_notional = 1000.0 / 1.01
        expected_fee = bought_notional * 0.01
        self.assertAlmostEqual(result.terminal_wealth,
                               1000.0 * 0.99 / 1.01, places=9)
        self.assertAlmostEqual(result.total_fees, 2 * expected_fee, places=9)
        trades = [t for t in result.trades if abs(t.notional_delta[0]) > 1e-8]
        self.assertEqual(len(trades), 2)
        self.assertAlmostEqual(trades[0].notional_delta[0], bought_notional, places=9)
        self.assertAlmostEqual(trades[1].notional_delta[0], -bought_notional, places=9)
        for trade in trades:
            self.assertAlmostEqual(trade.fee, expected_fee, places=9)
            self.assertAlmostEqual(trade.before_wealth - trade.after_wealth,
                                   trade.fee, places=9)
        self.assertTrue(all(abs(q) < 1e-10 for q in trades[-1].units_after))

    def test_05_future_suffix_cannot_change_past_decisions_or_trades(self):
        first = np.array([[1.10, 0.90], [0.90, 1.10], [1.05, 0.95],
                          [1.20, 0.80], [0.80, 1.20], [1.10, 0.90]])
        second = first.copy()
        cutoff = 3
        second[cutoff:] = [[0.30, 1.60], [1.80, 0.40], [0.50, 1.50]]
        a = self.run_path(first, PreviousWinner, fee=0.002)
        b = self.run_path(second, PreviousWinner, fee=0.002)
        self.assertEqual([d for d in a.decisions if d.step <= cutoff],
                         [d for d in b.decisions if d.step <= cutoff])
        self.assertEqual([t for t in a.trades if t.step <= cutoff],
                         [t for t in b.trades if t.step <= cutoff])
        self.assertNotAlmostEqual(a.terminal_wealth, b.terminal_wealth, places=6)

    def test_05b_observations_have_detached_readonly_past_only(self):
        seen = []

        class InspectPast:
            def decide(self, observation):
                seen.append(observation)
                return TargetWeights((0.0, 0.0))

        warmup = np.array([[0.95, 1.05], [1.02, 0.98]])
        future = np.array([[1.10, 0.90], [0.90, 1.10], [1.03, 0.97]])
        self.run_path(future, InspectPast, warmup=warmup)
        self.assertEqual(len(seen), 3)
        for obs in seen:
            expected = np.concatenate([warmup, future[:obs.step]], axis=0)
            np.testing.assert_array_equal(obs.history_gross, expected)
            self.assertEqual(len(obs.history_gross), len(warmup) + obs.step)
            self.assertIsNone(obs.history_gross.base)
            self.assertFalse(obs.history_gross.flags.writeable)
            self.assertFalse(np.shares_memory(obs.history_gross, future))
            with self.assertRaises(ValueError):
                obs.history_gross[0, 0] = 999.0

    def test_07_static_holdings_and_adaptive_weights_have_different_risks(self):
        gross = [[2.0, 1.0], [1.0, 2.0]]
        static = self.run_path(gross, lambda: BuyAndHold((0.5, 0.5)))
        adaptive = self.run_path(gross, lambda: ConstantWeights((0.5, 0.5)))
        self.assertAlmostEqual(static.terminal_wealth, 2000.0, places=9)
        self.assertAlmostEqual(adaptive.terminal_wealth, 2250.0, places=9)
        self.assertAlmostEqual(static.loss, -1000.0, places=9)
        self.assertAlmostEqual(adaptive.loss, -1250.0, places=9)
        self.assertAlmostEqual(empirical_var([static.loss] * 5, 0.9), -1000.0, places=9)
        self.assertAlmostEqual(empirical_var([adaptive.loss] * 5, 0.9), -1250.0, places=9)
        self.assertIsNone(static.decisions[1].target_weights)
        self.assertEqual(adaptive.decisions[1].target_weights, (0.5, 0.5))

    def test_locked_reserve_is_never_used_for_fees_or_new_positions(self):
        result = self.run_path([[0.01], [0.01]],
                               lambda: ConstantWeights((1.0,)),
                               fraction=0.4, fee=0.02)
        self.assertGreaterEqual(result.terminal_wealth, 600.0)
        self.assertLessEqual(result.loss, 400.0)
        self.assertGreater(result.total_fees, 0.0)
        for snapshot in result.snapshots:
            self.assertEqual(snapshot.reserve, 600.0)
            self.assertGreaterEqual(snapshot.active_cash, -1e-9)

    def test_negative_or_leveraged_targets_are_rejected(self):
        for weights in ((-0.1, 0.5), (0.7, 0.6)):
            with self.subTest(weights=weights):
                with self.assertRaises(ValueError):
                    self.run_path([[1.0, 1.0]],
                                  lambda: ConstantWeights(weights))


if __name__ == "__main__":
    unittest.main()
