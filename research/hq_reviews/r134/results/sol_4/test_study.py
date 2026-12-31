"""Авторские проверки знаменателей, долей покупок и открытых агрегатов"""

import json
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r134.results.sol_4 import study
from r134.results.sol_4.model import Outcome, Prediction
from test_model import NAMES, day, job


def outcome(i, y, p, next_ready=True):
    size = len(y)
    p = np.array(p, dtype=float)
    prediction = Prediction(
        day(i), day(i + 1), tuple(range(size)), (1,) * size,
        np.zeros((size, 4)), 24, day(i - 1), "OK", p, p, p,
    )
    return Outcome(prediction, next_ready, np.array(y, dtype=float))


class ScoringTest(unittest.TestCase):
    def test_paired_brier_first_averages_within_date(self):
        scores = study.Scores()
        for _ in range(3):
            scores.add(np.array([0]), np.array([[0.5], [0.4], [0.2]]))
            scores.add(np.ones(3), np.array([[0.5] * 3, [0.2] * 3, [0.5] * 3]))
        public = scores.public()
        self.assertEqual((public["days"], public["rows"]), (6, 12))
        self.assertAlmostEqual(public["tenure"], 0.4)
        self.assertAlmostEqual(public["logit"], 0.145)
        self.assertAlmostEqual(public["logit_minus_tenure"], -0.255)

    def test_conditional_diagnostic_excludes_only_full_refusal(self):
        windows = {period: study.Window() for period in ("strict", "full")}
        for i in range(1, 7):
            labelled = outcome(i, [1 if i == 6 else 0], [0.4], next_ready=i != 6)
            for w in windows.values():
                w.add(labelled)
        all_strict, diag_strict, *_ = study.score_rows(windows)
        self.assertEqual((all_strict["days"], diag_strict["days"]), (6, 5))
        self.assertEqual(windows["strict"].outcomes["next_refused"]["exits"], 1)
        self.assertEqual(diag_strict["status"], "ROUNDED_INTERVAL")
        self.assertLessEqual(diag_strict["delta_lower"], 0)
        self.assertGreater(diag_strict["delta_upper"], 0)
        self.assertIsNone(diag_strict["logit"])

    def test_calibration_exact_edges_see_one_in_top_bin(self):
        window = study.Window()
        window.add(outcome(1, [0, 0, 0, 0, 1, 1], [0.0, 0.2, 0.4, 0.6, 0.8, 1.0]))
        self.assertEqual([window.cells["logit", i].rows for i in range(5)], [1, 1, 1, 1, 2])

    def test_calibration_normalizes_within_date_and_protects_small_extension(self):
        windows = {period: study.Window() for period in ("strict", "full")}
        for i in range(1, 7):
            labelled = outcome(i, [1], [0.1]) if i % 2 else outcome(i, [0, 0], [0.1, 0.1])
            for w in windows.values():
                w.add(labelled)
        windows["full"].add(outcome(7, [1], [0.1]))
        index = {(r["period"], r["model"], r["bin"]): r for r in study.calibration_rows(windows)}
        strict = index["strict", "logit", 1]
        self.assertAlmostEqual(strict["observed_rate"], 0.5)
        self.assertAlmostEqual(strict["mean_predicted"], 0.1)
        self.assertEqual(index["full", "logit", 1]["status"], "UNKNOWN")


class CoverageAndMoneyTest(unittest.TestCase):
    def test_positive_part_and_dollar_weighted_shares(self):
        plans = {"H": {"x": (0.25, 0), "c": (0.125, 0.25), "nav": 100}}
        plans["B"] = plans["H"] | {"nav": 200}
        amounts = study.purchase_amounts(plans, 2)
        np.testing.assert_array_equal(amounts["H"], [12.5, 0])
        np.testing.assert_array_equal(amounts["B"], [25, 0])
        buckets = {(book, sample): study.PurchaseTotals() for book in study.BOOKS for sample in ("all", "next_ready")}
        windows = {period: study.Window() for period in ("strict", "full")}
        for i in range(1, 11):
            ready = i < 6
            label = outcome(i, [0, 1] if ready else [1, 1], [0.5, 0.5], next_ready=ready)
            nums = amounts if ready else {k: a * 4 for k, a in amounts.items()}
            study.record_outcome(label, nums, windows, buckets, day(30))
        self.assertEqual(buckets["H", "all"].public()["share_no_next_link_pct"], 80.0)
        self.assertEqual(buckets["H", "next_ready"].public()["share_no_next_link_pct"], 0.0)
        self.assertNotIn("denominator_usd", buckets["H", "all"].public())

    def test_scope_and_right_edge_include_nonadmission(self):
        def rows():
            for i in range(36):
                keys = () if i == 26 else ("ZZ1", "ZZ2")
                links = {} if i in (0, 26, 27) else None
                order = dict(nav=100, x=(0.1, 0.1), c=(0.0, 0.0))
                yield {"job": job(i, keys=keys, links=links), "books": dict.fromkeys(study.BOOKS, order)}

        result = study.study(rows(), days=tuple(day(i) for i in range(36)), names=NAMES, strict_end=day(32))
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["scope"], dict(signals=36, ready=35, strict_signals=32, strict_ready=31, evaluated=6))
        self.assertEqual(result["coverage"]["ended_origins"], 34)
        self.assertEqual(result["coverage"]["full_evaluated"], 9)
        self.assertEqual(result["coverage"]["right_censored_rows"], 2)
        self.assertEqual(result["coverage"]["last_label_status"], "UNKNOWN")
        self.assertEqual(result["outcomes"][3], {
            "period": "full", "next_group": "next_refused", "days": 1, "rows": 2, "exits": 2,
        })
        json.dumps(result, allow_nan=False)

    def test_short_stream_is_stop_and_tail_is_unknown(self):
        row = dict(job=job(0), books=dict.fromkeys(study.BOOKS, dict(nav=100, x=(0.1, 0.1), c=(0, 0))))
        result = study.study(iter([row]), days=(day(0), day(1)), names=NAMES, strict_end=day(1))
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(result["stops"], [{"day": day(1), "reason": "SIGNAL_STREAM_STOP"}])
        self.assertEqual(result["coverage"]["pending_rows"], 2)
        self.assertEqual(result["coverage"]["right_censored_rows"], 0)
        self.assertEqual(result["coverage"]["last_label_status"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
