"""Авторские пробы причинного порядка и фиксированной логистики"""

import sys
import unittest
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r134.results.sol_4 import model

NAMES = ("momentum_21", "volatility_21_annualized", "relative_volume_20", "atr_14_pct")


def day(index):
    return (date(2000, 1, 1) + timedelta(days=index)).isoformat()


def job(i, *, keys=("ZZ1", "ZZ2"), links=None, vol=None, atr=None):
    if links is None:
        links = {"ZZ1": "ZZ1"} if i and "ZZ1" in keys else {}
    if vol is None:
        vol = range(1, len(keys) + 1)
    if atr is None:
        atr = range(len(keys), 0, -1)
    rows = [(0, v, 1, a) for v, a in zip(vol, atr, strict=True)]
    return dict(day=day(i), end=day(i + 1), keys=keys, links=links, ready=bool(keys), features=rows)


class TemporalTest(unittest.TestCase):
    def test_strict_training_end_and_common_warmup(self):
        forecaster = model.Forecaster(NAMES)
        for i in range(25):
            prediction, _ = forecaster.observe(job(i))
            self.assertEqual(prediction.status, "WARMUP")
            self.assertIsNone(prediction.rate)
        self.assertEqual(prediction.training_days, 23)
        self.assertEqual(prediction.trained_through, day(23))
        prediction, label = forecaster.observe(job(25))
        self.assertEqual(prediction.status, "OK")
        self.assertEqual(prediction.training_days, 24)
        self.assertEqual(prediction.trained_through, day(24))
        self.assertEqual(label.prediction.end, day(25))
        self.assertEqual(forecaster.history[-1].end, day(25))

    def test_future_replacement_preserves_old_probabilities(self):
        def branch(future):
            engine = model.Forecaster(NAMES)
            for i in range(26):
                past, _ = engine.observe(job(i))
            next_prediction, outcome = engine.observe(future)
            return past, next_prediction, outcome

        kept = branch(job(26, links={"ZZ1": "ZZ1", "ZZ2": "ZZ2"}))
        stopped = branch(job(26, keys=(), links={}))
        for field in ("logit", "rate", "tenure"):
            np.testing.assert_array_equal(getattr(kept[0], field), getattr(stopped[0], field))
        self.assertIs(kept[2].prediction, kept[0])
        self.assertIs(stopped[2].prediction, stopped[0])
        np.testing.assert_array_equal(kept[2].y, [0, 0])
        np.testing.assert_array_equal(stopped[2].y, [1, 1])

    def test_age_follows_link_through_rename_and_resets_without_it(self):
        engine = model.Forecaster(NAMES)
        engine.observe(job(0))
        signal, outcome = engine.observe(job(1, keys=("ZZ2", "ZZ3"), links={"ZZ3": "ZZ1"}))
        self.assertEqual(signal.ages, (1, 2))
        np.testing.assert_array_equal(outcome.y, [0, 1])
        engine.observe(job(2, keys=(), links={}))
        signal, outcome = engine.observe(job(3, keys=("ZZ3",), links={}))
        self.assertEqual(signal.ages, (1,))
        self.assertIsNone(outcome)

    def test_duplicate_prior_or_calendar_gap_stops(self):
        engine = model.Forecaster(NAMES)
        engine.observe(job(0))
        with self.assertRaisesRegex(ValueError, "SIGNAL_LINKS"):
            engine.observe(job(1, links={"ZZ1": "ZZ1", "ZZ2": "ZZ1"}))
        with self.assertRaisesRegex(ValueError, "SIGNAL_CALENDAR"):
            engine.observe(job(2))

    def test_one_class_still_gives_both_controls(self):
        engine = model.Forecaster(NAMES)
        engine.observe(job(0))
        for i in range(1, 26):
            prediction, _ = engine.observe(job(i, links={"ZZ1": "ZZ1", "ZZ2": "ZZ2"}))
        self.assertEqual(prediction.status, "ONE_CLASS")
        np.testing.assert_array_equal(prediction.rate, [0, 0])
        np.testing.assert_array_equal(prediction.tenure, [0, 0])
        self.assertIsNone(prediction.logit)
        self.assertEqual(engine.fit_attempts, 0)

    def test_fit_failure_has_no_substituted_probability(self):
        engine = model.Forecaster(NAMES)
        for i in range(25):
            engine.observe(job(i))
        with patch.object(model, "logistic", side_effect=model.FitError):
            prediction, _ = engine.observe(job(25))
        self.assertEqual(prediction.status, "FIT_STOP")
        self.assertIsNone(prediction.logit)
        self.assertIsNotNone(prediction.tenure)


class FeaturesAndLossTest(unittest.TestCase):
    def test_midrank_and_interaction(self):
        engine = model.Forecaster(NAMES)
        prediction, _ = engine.observe(job(0, keys=("ZZ1", "ZZ2", "ZZ3"), vol=[1, 1, 4], atr=[5, 1, 3]))
        x = prediction.features
        np.testing.assert_allclose(x[:, 1], [1 / 3, 1 / 3, 5 / 6])
        np.testing.assert_allclose(x[:, 2], [5 / 6, 1 / 6, 1 / 2])
        np.testing.assert_allclose(x[:, 3], x[:, 0] * x[:, 1])

    def test_equal_date_weight_and_age_fallback(self):
        history = [
            model.TrainingDate(day(1), np.zeros((1, 4)), (1,), np.array([1.0])),
            model.TrainingDate(day(2), np.zeros((3, 4)), (1, 2, 4), np.zeros(3)),
        ]
        _, ages, labels, weights = model.training_arrays(history)
        rate, tenure = model.baselines(ages, labels, weights, (1, 2, 3, 5))
        np.testing.assert_allclose(weights, [1, 1 / 3, 1 / 3, 1 / 3])
        np.testing.assert_allclose(rate, [0.5] * 4)
        np.testing.assert_allclose(tenure, [0.75, 0, 0, 0])
        _, missing = model.baselines(ages[:1], labels[:1], weights[:1], (4,))
        np.testing.assert_array_equal(missing, [1])

    def test_constant_columns_stay_zero_in_future(self):
        past = np.array([[3., 1.], [3., 3.]])
        now = np.array([[100., 1.]])
        design, current = model.standardize(past, now, np.array([1., 3.]))
        np.testing.assert_array_equal(design[:, 1], [0, 0])
        np.testing.assert_array_equal(current[:, 1], [0])
        self.assertAlmostEqual(np.average(design[:, 2], weights=[1, 3]), 0)

    def test_exact_loss_and_gradient(self):
        design = np.array([[1., 2.], [1., -1.]])
        y = np.array([0., 1.])
        w = np.array([0.75, 0.25])
        theta = np.array([0.2, 0.7])
        loss, grad = model.loss_gradient(theta, design, y, w)
        expected = 0.75 * np.logaddexp(0., 1.6) + 0.25 * np.logaddexp(0., 0.5) + 0.5 * 0.7 ** 2
        self.assertAlmostEqual(loss, expected)
        for i in range(2):
            adj = np.eye(2)[i] * 1e-6
            up, _ = model.loss_gradient(theta + adj, design, y, w)
            down, _ = model.loss_gradient(theta - adj, design, y, w)
            self.assertAlmostEqual(grad[i], (up - down) / 2e-6, places=8)

    def test_intercept_fit_matches_weighted_exit_share(self):
        x = np.zeros((2, 4))
        rates = model.logistic(x, np.array([0., 1.]), np.array([1., 3.]), np.ones((1, 4)), 0.75)
        np.testing.assert_allclose(rates, [0.75], atol=1e-10)

    def test_stalled_optimizer_is_polished_with_same_weighted_loss(self):
        x = np.zeros((2, 4))
        y, weights = np.array([0., 1.]), np.array([1., 3.])
        initial = np.array([np.log(3.) + 0.0001, 0., 0., 0., 0.])
        design, _ = model.standardize(x, x, weights)
        _, before = model.loss_gradient(initial, design, y, weights)
        self.assertGreater(np.max(np.abs(before)), 1e-6)
        with patch.object(model, "minimize", return_value=SimpleNamespace(x=initial)):
            predictions = model.logistic(x, y, weights, x, 0.75)
        np.testing.assert_allclose(predictions, [0.75, 0.75], rtol=0, atol=1e-8)


if __name__ == "__main__":
    unittest.main()
