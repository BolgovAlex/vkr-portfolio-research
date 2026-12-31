"""Авторские проверки общего знаменателя и оценки потерь"""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r135.results.sol_4 import metrics, run


def month(y, probabilities, *, buy=None, next_ready=True):
    return metrics.Month(np.array(y, dtype=float), np.array(probabilities, dtype=float), buy, next_ready)


class ScoresTest(unittest.TestCase):
    def test_purchase_weights_after_existing_positions(self):
        order = {"x": (0.25, 0.125, 0.375), "c": (0.125, 0.25, 0.125)}
        b = metrics.buy_weights(order, 3)
        np.testing.assert_allclose(b, [1 / 3, 0, 2 / 3])
        m = month([1, 0, 1], [[0.5, 0, 1]] * 4, buy=b)
        np.testing.assert_allclose(metrics.month_scores(m, "h_buys"), [1 / 12] * 4)
        np.testing.assert_allclose(metrics.month_scores(m, "equal"), [1 / 12] * 4)
        changed = month([1, 0, 1], [[1, 1, 1]] * 4, buy=b)
        np.testing.assert_allclose(metrics.month_scores(changed, "h_buys"), [0] * 4)
        np.testing.assert_allclose(metrics.month_scores(changed, "equal"), [1 / 3] * 4)
        self.assertIsNone(metrics.buy_weights(order | {"x": order["c"]}, 3))
        self.assertIsNone(metrics.month_scores(month([0], [[0.5]] * 4), "h_buys"))

    def test_refused_basket_requires_all_exits(self):
        row = dict(lost=[1, 1], next_ready=False, order=dict(x=(0.1, 0.2), c=(0, 0)))
        forecast = dict.fromkeys(metrics.MODELS, [0.2, 0.4])
        parsed = metrics.make_month(row, forecast)
        self.assertFalse(parsed.next_ready)
        with self.assertRaisesRegex(ValueError, "NEXT_ADMISSION"):
            metrics.make_month(row | {"lost": [1, 0]}, forecast)

    def test_pair_direction_and_ties(self):
        m = month(
            [1, 1, 0, 0],
            [[0.8, 0.4, 0.4, 0.2], [0.2, 0.4, 0.4, 0.8], [0.5] * 4, [0.8, 0.9, 0.5, 0.6]],
        )
        values, count = metrics.auc_pairs(m)
        self.assertEqual(count, 4)
        np.testing.assert_array_equal(values, [0.875, 0.125, 0.5, 1])
        refused = month([1, 1], [[0.5, 0.3]] * 4, next_ready=False)
        stays = month([0, 0], [[0.5, 0.3]] * 4)
        values = metrics.auc_summary([m] * 5 + [None, refused, stays])
        self.assertEqual((values["auc_days"], values["pairs"]), (5, 20))
        self.assertEqual((values["all_lost_days"], values["all_stay_days"], values["next_refused_days"]), (1, 1, 1))

    def test_calendar_keeps_nan_slots_and_drops_empty_resamples(self):
        deltas = np.array([np.nan, 2., np.nan, 4.])
        indices = np.array([[0, 1, 2], [0, 2, 2], [1, 2, 3], [3, 0, 0]])
        low, high, n = metrics.bootstrap(deltas, indices)
        self.assertEqual(n, 3)
        self.assertAlmostEqual(low, 2.05)
        self.assertAlmostEqual(high, 3.95)
        self.assertEqual(metrics.bootstrap(np.full(4, np.nan), indices), (None, None, 0))

    def test_deterministic_circular_blocks_are_truncated_to_calendar(self):
        sample = metrics.circular_indices(5, 3, repeats=10)
        np.testing.assert_array_equal(sample, metrics.circular_indices(5, 3, repeats=10))
        self.assertEqual(sample.shape, (10, 5))
        np.testing.assert_array_equal(sample[:, 1], (sample[:, 0] + 1) % 5)
        np.testing.assert_array_equal(sample[:, 2], (sample[:, 1] + 1) % 5)
        np.testing.assert_array_equal(sample[:, 4], (sample[:, 3] + 1) % 5)

    def test_rare_refusal_kept_in_main_and_protected_in_diagnostic(self):
        p = [[0.5, 0.5], [0.5, 0.5], [0.4, 0.6], [0.2, 0.8]]
        ready = month([0, 1], p, buy=np.array([0.75, 0.25]))
        refused = month([1, 1], p, buy=np.array([0.75, 0.25]), next_ready=False)
        original = metrics.circular_indices
        with patch.object(metrics, "circular_indices", side_effect=lambda n, b: original(n, b, repeats=30)):
            scores, intervals = metrics.brier_summary("strict", [ready] * 5 + [None, refused])
        all_rows, diagnostic = scores[:2]
        self.assertEqual((all_rows["days"], diagnostic["days"]), (6, 5))
        self.assertEqual(diagnostic["status"], "ROUNDED_INTERVAL")
        self.assertIsNone(diagnostic["logit"])
        selection = next(
            r for r in intervals if (r["sample"], r["weight"], r["left"], r["right"], r["block"])
            == ("next_ready", "equal", "logit", "age_vol", 6)
        )
        self.assertIsNone(selection["delta"])
        self.assertLessEqual(selection["disclosure_lower"], -0.12 + 1e-12)
        self.assertGreaterEqual(selection["disclosure_upper"], -0.12 - 1e-12)


class CalibrationTest(unittest.TestCase):
    def test_binary_decomposition_includes_within_bin_term(self):
        p = np.array([0.22, 0.38, 0.8, 1.0])
        y = np.array([0., 1., 1., 1.])
        w = np.array([0.1, 0.4, 0.2, 0.3])
        rows, pieces = metrics.model_components(p, y, w, np.array([1, 2, 1, 2]))
        self.assertEqual([r["rows"] for r in rows], [0, 2, 0, 0, 2])
        rebuilt = pieces["reliability"] - pieces["resolution"] + pieces["uncertainty"] + pieces["within_bin"]
        self.assertAlmostEqual(rebuilt, float(w @ ((p - y) ** 2)))
        self.assertNotEqual(pieces["within_bin"], 0)

    def test_hiding_small_nested_group_also_hides_complement(self):
        rows = [
            {"period": period, "weight": "equal", "model": "logit", "bin": b, "days": n,
             "mean_predicted": 0.25, "observed_rate": 0.20, "gap": -0.05}
            for period, counts in (("strict", (7, 12, 8)), ("late", (1, 9, 7)), ("full", (8, 21, 15)))
            for b, n in enumerate(counts, 1)
        ]
        index = {(r["period"], r["bin"]): r for r in metrics.publish_calibration(rows)}
        self.assertEqual(index["full", 1]["status"], "UNKNOWN")
        self.assertIsNone(index["full", 2]["mean_predicted"])
        self.assertEqual(index["full", 3]["status"], "OK")


class CallbackTest(unittest.TestCase):
    def test_collector_does_not_add_a_score_to_shared_trials(self):
        collector = run.Collector()
        s = {"day": "2010-03-31", "link_ok": True, "scores": {"logit": [-0.6], "tenure": [-0.3]}}
        with patch.object(run, "predict", return_value={"vol_only": [0.2], "age_vol": [0.4]}):
            self.assertEqual(collector.collect(s), {})
        self.assertEqual(collector.fit_dates, 1)
        forecasts = collector.by_day[s["day"]]
        self.assertAlmostEqual(forecasts["logit"][0], 0.6)
        self.assertAlmostEqual(forecasts["age_vol"][0], 0.4)

    def test_physical_prefix_uses_no_later_forecast_rows(self):
        old = {"d1": {}, "d2": {"age_vol": np.array([0.3])}}
        with_future = old | {"d3": {"age_vol": np.array([0.9])}}
        self.assertEqual(run.match_prefix(with_future, old, ("d1", "d2")), 1)
        changed = old | {"d2": {"age_vol": np.array([0.7])}}
        with self.assertRaisesRegex(ValueError, "PREFIX_PREDICTIONS"):
            run.match_prefix(with_future, changed, ("d1", "d2"))


if __name__ == "__main__":
    unittest.main()
