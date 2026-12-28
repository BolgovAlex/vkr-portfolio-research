"""A6 internal-audit regressions; these are technical, synthetic fixtures."""

import math
import unittest

import numpy as np

from annual_risk.engine import SimulationConfig, simulate_path
from annual_risk.policies import BuyAndHold, CashOnly
from annual_risk.risk import summarize_risk
from annual_risk.contracts import TargetWeights
from annual_risk.ledger import PortfolioState, execute_target, liquidate


class AccountingAuditRegressions(unittest.TestCase):
    def test_public_ledger_rejects_negative_fees_before_mutating_state(self):
        # Engine already validated fees in A5. Direct public ledger calls now
        # receive the same guard, so an invalid fee cannot become a cash rebate.
        for action in ("rebalance", "liquidation"):
            with self.subTest(action=action):
                state = PortfolioState(0.0, 0.0, np.array([1.0]))
                with self.assertRaises(ValueError):
                    if action == "rebalance":
                        execute_target(state, np.array([100.0]), TargetWeights((0.0,)), np.array([-.1]), 0)
                    else:
                        liquidate(state, np.array([100.0]), np.array([-.1]), 0)
                self.assertEqual(state.active_cash, 0.0)
                np.testing.assert_array_equal(state.units, [1.0])

    def test_twenty_equal_weights_are_not_false_leverage(self):
        # A5 accepted this in BuyAndHold but rejected np.sum(weights)=1+1 ULP.
        capital, fee = 1000.0, 0.002
        result = simulate_path(
            np.ones((1, 20)),
            config=SimulationConfig(capital, 1.0, fee),
            strategy_factory=lambda: BuyAndHold((0.05,) * 20),
        )
        expected = capital * (1.0 - fee) / (1.0 + fee)
        self.assertAlmostEqual(result.terminal_wealth, expected, delta=1e-9)
        self.assertAlmostEqual(result.total_fees, capital - expected, delta=1e-9)
        self.assertTrue(all(s.active_cash >= 0 for s in result.snapshots))

    def test_large_reserve_does_not_cause_false_balance_failure(self):
        # A5 raised on a total-wealth residual of 1.1920928955078125e-7,
        # exactly one ULP, while the active-account residual was zero.
        capital, fraction, fee = 1_000_000_123.45, 1e-7, 0.002
        result = simulate_path(
            np.ones((1, 1)),
            config=SimulationConfig(capital, fraction, fee),
            strategy_factory=lambda: BuyAndHold((1.0,)),
        )
        # The small account is allocated as the exact monetary residual;
        # its rounding difference from f*C is bounded at the scale of C.
        active_initial = capital - result.reserve
        self.assertAlmostEqual(active_initial, capital * fraction,
                               delta=math.ulp(capital))
        active_terminal = active_initial * (1.0 - fee) / (1.0 + fee)
        fee_total = 2.0 * active_initial * fee / (1.0 + fee)
        self.assertAlmostEqual(result.snapshots[-1].active_cash, active_terminal,
                               delta=1e-10)
        self.assertAlmostEqual(result.total_fees, fee_total, delta=1e-12)
        self.assertAlmostEqual(result.terminal_wealth, capital - fee_total,
                               delta=4.0 * math.ulp(capital))
        self.assertTrue(all(s.reserve == result.reserve for s in result.snapshots))
        for trade in result.trades:
            total_tolerance = 4.0 * math.ulp(max(trade.before_wealth, trade.after_wealth))
            self.assertLessEqual(abs(trade.before_wealth - trade.fee - trade.after_wealth),
                                 total_tolerance)

    def test_cash_split_does_not_create_strict_zero_limit_exceedances(self):
        # A5 computed f*C and (1-f)*C separately. At f=.07 or .33 this
        # created a one-ULP loss and made every cash-only path exceed L=0.
        for capital, fraction in ((1000.0, .07), (1000.0, .33), (1e6, .07),
                                  (1234.57, .1)):
            with self.subTest(capital=capital, fraction=fraction):
                result = simulate_path(
                    np.array([[.7, 1.3], [1.2, .5]]),
                    config=SimulationConfig(capital, fraction, .002, 1),
                    strategy_factory=CashOnly,
                )
                self.assertTrue(all(s.wealth == capital for s in result.snapshots))
                self.assertEqual(result.terminal_wealth, capital)
                self.assertEqual(result.loss, 0.0)
                self.assertEqual(result.total_fees, 0.0)
                report = summarize_risk([result.loss] * 100, .9, 0.0, .95)
                self.assertEqual(report.exceedances, 0)
                self.assertTrue(report.model_limit_confirmed)


if __name__ == '__main__':
    unittest.main()
