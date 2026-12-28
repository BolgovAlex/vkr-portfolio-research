"""Completed-label and model-update controls (standard-library unittest)."""
import unittest

import numpy as np

from annual_risk.contracts import Observation
from annual_risk.policies import (
    BuyAndHold, CashOnly, PastSignPolicy, ToyRidgePolicy, completed_examples,
)


def observation(history, step=0):
    history = np.array(history, dtype=float, copy=True)
    history.setflags(write=False)
    assets = history.shape[1]
    return Observation(
        step=step, history_gross=history, prices=(100.0,) * assets,
        units=(0.0,) * assets, active_cash=1000.0, reserve=0.0,
        initial_capital=1000.0, horizon_steps=252,
    )


class CompletedLabelsTests(unittest.TestCase):
    def test_exact_feature_label_boundaries_exclude_unfinished_label(self):
        log_returns = np.arange(1, 11, dtype=float).reshape(-1, 1) / 100
        X, y, starts, ends = completed_examples(np.exp(log_returns), 2, 3)
        np.testing.assert_array_equal(starts, [2, 5])
        np.testing.assert_array_equal(ends, [5, 8])
        np.testing.assert_allclose(X[:, 0], [0.03, 0.09], atol=1e-14)
        np.testing.assert_allclose(y[:, 0], [0.12, 0.21], atol=1e-14)
        self.assertLessEqual(int(ends.max()), len(log_returns))

    def test_label_becomes_available_only_at_end_boundary(self):
        history = np.exp(np.arange(1, 12, dtype=float).reshape(-1, 1) / 100)
        before = completed_examples(history[:10], 2, 3)
        after = completed_examples(history[:11], 2, 3)
        self.assertEqual(before[3].tolist(), [5, 8])
        self.assertEqual(after[3].tolist(), [5, 8, 11])
        np.testing.assert_allclose(before[0], after[0][:-1])
        np.testing.assert_allclose(before[1], after[1][:-1])

    def test_empty_examples_keep_asset_dimension(self):
        X, y, starts, ends = completed_examples(np.ones((2, 3)), 3, 2)
        self.assertEqual(X.shape, (0, 3))
        self.assertEqual(y.shape, (0, 3))
        self.assertEqual(len(starts), 0)
        self.assertEqual(len(ends), 0)

    def test_invalid_data_or_hyperparameters_rejected(self):
        for history in (np.ones(4), np.ones((4, 0)), [[0.0]], [[np.nan]]):
            with self.assertRaises(ValueError):
                completed_examples(history, 1, 1)
        for value in (0, -1, 1.5, True):
            with self.assertRaises(ValueError):
                completed_examples(np.ones((8, 1)), value, 1)


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.history = np.exp(np.array([
            .01, .02, -.005, .03, .015, -.02, .007, .014, .04, -.01,
        ]).reshape(-1, 1))

    def test_cash_buy_and_hold_and_adaptive_rule_are_distinct(self):
        obs = observation(np.array([[1.02, .99], [1.03, .98]]))
        self.assertEqual(CashOnly().decide(obs).risky_weights, (0.0, 0.0))
        hold = BuyAndHold((.5, .5))
        self.assertEqual(hold.decide(obs).risky_weights, (.5, .5))
        self.assertIsNone(hold.decide(obs))
        self.assertEqual(PastSignPolicy(1).decide(obs).risky_weights, (1.0, 0.0))
        new_obs = observation(np.array([[1.02, .99], [.97, 1.02]]), step=1)
        self.assertEqual(PastSignPolicy(1).decide(new_obs).risky_weights, (0.0, 1.0))

    def test_frozen_coefficients_but_new_features(self):
        policy = ToyRidgePolicy(lookback=2, horizon=2, penalty=.001, refit=False)
        policy.decide(observation(self.history[:8]))
        coefficient, intercept = policy.coef_.copy(), policy.intercept_.copy()
        prediction = policy.last_prediction_.copy()
        policy.decide(observation(self.history[:10], step=2))
        np.testing.assert_array_equal(policy.coef_, coefficient)
        np.testing.assert_array_equal(policy.intercept_, intercept)
        self.assertEqual(len(policy.audit), 1)
        self.assertEqual(policy.audit[0]["available_rows"], 8)
        self.assertFalse(np.array_equal(prediction, policy.last_prediction_))
        expected = intercept + coefficient * np.log(self.history[8:10]).sum(axis=0)
        np.testing.assert_allclose(policy.last_prediction_, expected)

    def test_refitting_uses_only_completed_new_labels(self):
        policy = ToyRidgePolicy(lookback=2, horizon=2, penalty=.001, refit=True)
        policy.decide(observation(self.history[:8]))
        old_coef = policy.coef_.copy()
        policy.decide(observation(self.history[:9], step=1))
        self.assertEqual(policy.audit[-1]["label_ends"], [4, 6, 8])
        np.testing.assert_array_equal(policy.coef_, old_coef)
        policy.decide(observation(self.history[:10], step=2))
        self.assertEqual(policy.audit[-1]["label_ends"], [4, 6, 8, 10])
        self.assertFalse(np.array_equal(policy.coef_, old_coef))
        self.assertEqual(len(policy.audit), 3)
        for fit in policy.audit:
            self.assertTrue(all(end <= fit["available_rows"] for end in fit["label_ends"]))

    def test_identical_available_prefix_produces_identical_fit(self):
        changed = self.history.copy()
        changed[8:] = [[3.0], [.01]]
        p1 = ToyRidgePolicy(2, 2, .001, True)
        p2 = ToyRidgePolicy(2, 2, .001, True)
        w1 = p1.decide(observation(self.history[:8]))
        w2 = p2.decide(observation(changed[:8]))
        np.testing.assert_array_equal(p1.coef_, p2.coef_)
        np.testing.assert_array_equal(p1.intercept_, p2.intercept_)
        self.assertEqual(w1.risky_weights, w2.risky_weights)

    def test_insufficient_initial_history_stays_cash_when_frozen(self):
        policy = ToyRidgePolicy(2, 2, .001, False)
        self.assertEqual(policy.decide(observation(self.history[:2])).risky_weights, (0.0,))
        self.assertEqual(policy.decide(observation(self.history)).risky_weights, (0.0,))
        self.assertIsNone(policy.coef_)
        self.assertEqual(len(policy.audit), 1)
        self.assertFalse(policy.audit[0]["fitted"])

    def test_unpenalized_constant_feature_has_finite_fallback(self):
        policy = ToyRidgePolicy(2, 2, 0.0, True)
        result = policy.decide(observation(np.ones((10, 2))))
        np.testing.assert_array_equal(policy.coef_, [0.0, 0.0])
        np.testing.assert_array_equal(policy.intercept_, [0.0, 0.0])
        self.assertEqual(result.risky_weights, (0.0, 0.0))


if __name__ == "__main__":
    unittest.main()
