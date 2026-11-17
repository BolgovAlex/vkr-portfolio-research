"""Focused internal A6 regressions for causal replay and path isolation.

All intervals are artificial test steps. A shortened final holding period is
permitted; these tests do not require the toy's forecast horizon to change.
"""

import unittest

import numpy as np

from annual_risk.engine import SimulationConfig, simulate_losses, simulate_path
from annual_risk.policies import BuyAndHold, PastSignPolicy, ToyRidgePolicy


class ObservedToyRidge(ToyRidgePolicy):
    """Record fitted state without changing the real policy's decisions."""

    def __init__(self, refit):
        super().__init__(lookback=2, horizon=2, penalty=.001, refit=refit)
        self.model_states = []
        self.observation_boundaries = []

    def decide(self, observation):
        target = super().decide(observation)
        self.model_states.append((
            observation.step,
            None if self.coef_ is None else tuple(self.coef_),
            None if self.intercept_ is None else tuple(self.intercept_),
            None if self.last_prediction_ is None else tuple(self.last_prediction_),
        ))
        self.observation_boundaries.append((
            observation.step, observation.initial_capital, observation.horizon_steps,
        ))
        return target


class CausalReplayAuditTests(unittest.TestCase):
    def setUp(self):
        self.config = SimulationConfig(1000., .75, .002, rebalance_every=2)
        self.warmup = np.exp(np.array([
            [.01, -.01], [.02, -.03], [-.005, .02], [.03, .01],
            [.015, -.02], [-.02, .03], [.007, -.005], [.014, .01],
        ]))
        self.first = np.exp(np.array([
            [.04, -.01], [-.01, .04], [.02, -.02], [-.03, .03],
            [.015, -.05], [.01, -.02], [.03, -.01], [.01, -.04],
        ]))
        self.cutoff = 4
        self.second = self.first.copy()
        self.second[self.cutoff:] = np.exp(np.array([
            [-.6, .6], [.7, -.7], [-.4, .5], [.5, -.4],
        ]))

    def test_toy_ridge_future_suffix_cannot_change_past_fits_or_trades(self):
        for refit in (False, True):
            with self.subTest(refit=refit):
                models = []

                def factory():
                    model = ObservedToyRidge(refit=refit)
                    models.append(model)
                    return model

                runs = [simulate_path(
                    path, config=self.config, strategy_factory=factory,
                    warmup_gross=self.warmup,
                ) for path in (self.first, self.second)]

                # The cutoff is a decision boundary. Its next return is still
                # unknown, so its decision, fit and trade must also be equal.
                for field in ("decisions", "trades", "snapshots"):
                    prefixes = [[x for x in getattr(run, field)
                                 if x.step <= self.cutoff] for run in runs]
                    self.assertEqual(prefixes[0], prefixes[1], field)
                audits = [[x for x in run.policy_audit
                           if x["step"] <= self.cutoff] for run in runs]
                self.assertEqual(audits[0], audits[1])
                model_prefixes = [[x for x in model.model_states
                                   if x[0] <= self.cutoff] for model in models]
                self.assertEqual(model_prefixes[0], model_prefixes[1])
                self.assertIsNotNone(model_prefixes[0][0][1])
                for run in runs:
                    self.assertEqual(len(run.policy_audit), 4 if refit else 1)
                    for fit in run.policy_audit:
                        self.assertTrue(all(end <= fit["available_rows"]
                                            for end in fit["label_ends"]))
                self.assertNotAlmostEqual(runs[0].terminal_wealth,
                                          runs[1].terminal_wealth, places=6)

    def test_fresh_factories_isolate_identical_and_reordered_paths(self):
        paths = np.stack([self.first, self.second, self.first])
        permutation = np.array([1, 2, 0])
        factories = (
            ("buy_and_hold", lambda: BuyAndHold((.5, .5))),
            ("frozen", lambda: ToyRidgePolicy(2, 2, .001, False)),
            ("refit", lambda: ToyRidgePolicy(2, 2, .001, True)),
        )
        for name, factory in factories:
            with self.subTest(policy=name):
                losses = simulate_losses(
                    paths, config=self.config, strategy_factory=factory,
                    warmup_gross=self.warmup,
                )
                reordered = simulate_losses(
                    paths[permutation], config=self.config,
                    strategy_factory=factory, warmup_gross=self.warmup,
                )
                self.assertEqual(losses[0], losses[2])
                np.testing.assert_array_equal(reordered, losses[permutation])

    def test_partial_final_period_keeps_original_capital_endpoint_and_cash(self):
        models = []

        def factory():
            model = ObservedToyRidge(refit=True)
            models.append(model)
            return model

        result = simulate_path(
            self.first[:3], config=self.config, strategy_factory=factory,
            warmup_gross=self.warmup,
        )
        self.assertEqual([x.step for x in result.decisions], [0, 2])
        self.assertEqual(models[0].observation_boundaries,
                         [(0, 1000., 3), (2, 1000., 3)])
        terminal_sale = result.trades[-1]
        self.assertEqual((terminal_sale.kind, terminal_sale.step),
                         ("liquidation", 3))
        self.assertTrue(any(delta < 0 for delta in terminal_sale.notional_delta))
        final = result.snapshots[-1]
        self.assertEqual(final.step, 3)
        self.assertEqual(final.units, (0., 0.))
        self.assertEqual(final.reserve, 250.)
        self.assertEqual(final.active_cash + final.reserve, result.terminal_wealth)
        self.assertEqual(result.initial_capital, 1000.)
        self.assertEqual(result.loss, 1000. - result.terminal_wealth)

    def test_adaptive_signal_trades_before_next_return_is_revealed(self):
        result = simulate_path(
            np.array([[2.], [.5]]),
            config=SimulationConfig(1000., .75, 0., rebalance_every=1),
            strategy_factory=lambda: PastSignPolicy(1),
        )
        self.assertEqual([x.target_weights for x in result.decisions],
                         [(0.,), (1.,)])
        # Cash during the initial doubling; then 750 loses half its value.
        # The protected reserve remains 250, giving 250 + 750 * .5 = 625.
        self.assertAlmostEqual(result.terminal_wealth, 625., places=9)
        self.assertAlmostEqual(result.loss, 375., places=9)


if __name__ == "__main__":
    unittest.main()
