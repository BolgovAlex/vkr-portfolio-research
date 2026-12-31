"""Синтетические проверки календаря, потерь, выбора размера и раскрытия"""

import sys
import unittest
from copy import deepcopy
from math import fsum, log, log1p
from pathlib import Path
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r152 import feed
from r152.results.astra.api import forecast, _observe
from r152.results.astra.disclosure import intervals_safe, signed_sums
from r152.results.astra.example import example
from r152.results.astra.run import decide


def active(y) -> dict:
    return dict(ready=True, y=dict(E=y, HALF=y / 2),
                stats=dict(E=dict(H=dict(v=.02), B=dict(v=.01)),
                           HALF=dict(H=dict(v=.005), B=dict(v=.002))))


class TestForecast(unittest.TestCase):
    def test_calendar_and_gap(self):
        rows: tuple[dict, ...] = tuple(active(.10 if i % 2 else -.10) if i < 205 else {"ready": False}
                     for i in range(270))
        saved = deepcopy(rows)
        got = forecast(rows)
        self.assertEqual(rows, saved)
        self.assertEqual(set(got), {"n", "mean", "low", "high", "gap_mse"})
        self.assertEqual(got["n"], 205)
        actual = [r["y"]["E"] for r in rows if r["ready"]]
        levels = [y - log1p(y) for y in actual]
        gaps = [l - (y / 2 - log1p(y / 2)) for y, l in zip(actual, levels, strict=True)]
        self.assertAlmostEqual(got["mean"], log(.5) + 50 * fsum(levels) / 205)
        self.assertAlmostEqual(got["gap_mse"], (.008 - .015) * (.023 - 2 * fsum(gaps) / 205))
        values = [x["score"] if (x := _observe(r)) else None for r in rows]
        expected = feed.interval(values, 6)
        self.assertEqual((got["low"], got["high"]), (expected["low"], expected["high"]))

    def test_weighted_percentiles_and_empty_draw(self):
        values = [log(.5), None, log(.5) + 1]
        idx = np.array([[0, 0, 1], [1, 2, 0], [1, 1, 2]])
        with patch.object(feed, "DAYS", range(4)), patch.object(feed, "block_indices", return_value=idx):
            report: dict = feed.interval(values, 6)
            self.assertAlmostEqual(report["low"], log(.5) + .025)
            self.assertAlmostEqual(report["high"], log(.5) + .975)
            with self.assertRaises(ValueError):
                feed.interval([None, None, 2], 6)

    def test_zero_observation_is_not_missing(self):
        zero = _observe(active(0))
        if zero is None:
            self.fail("Нуль должен входить в оценку")
        self.assertAlmostEqual(zero["score"], log(.5))
        self.assertIsNone(_observe({"ready": False}))
        for invalid in (0, -1, float("inf"), float("nan")):
            row = active(0)
            row["stats"]["E"]["B"]["v"] = invalid
            with self.assertRaises(ValueError):
                _observe(row)
        self.assertGreater(feed.loss(1e-12), 0)

    def test_better_level_and_gap_can_lose(self):
        truth, h, b = example()
        self.assertLess(b["expected_s"], h["expected_s"])
        self.assertLess(abs(b["v_e_bp"] - truth["v_e_bp"]), abs(h["v_e_bp"] - truth["v_e_bp"]))
        self.assertLess(abs(b["gap_error_bp"]), abs(h["gap_error_bp"]))
        self.assertEqual((truth["chosen"], h["chosen"], b["chosen"]), ("HALF", "HALF", "E"))
        self.assertAlmostEqual(truth["criterion_bp"], -73.09674358388865)
        for amplitude, expected in ((.36, h), (.14, b)):
            outcomes = (.016 - amplitude, .016 + amplitude)
            e = fsum(feed.loss(y) for y in outcomes) / 2
            half = fsum(feed.loss(y / 2) for y in outcomes) / 2
            self.assertAlmostEqual(e - half, expected["gap_bp"] / 1e4)

    def test_tie_favors_half(self):
        stats = {s: {k: dict(v=.01, mu=0.0) for k in feed.LAWS} for s in feed.SIZES}
        points = {s: dict(A=1.0) for s in feed.SIZES}
        stats["E"]["H"]["mu"] = feed.EPS
        self.assertEqual(decide(stats, points), {"H": "HALF", "B": "HALF"})
        stats["E"]["B"]["v"] -= .001
        self.assertEqual(decide(stats, points), {"H": "HALF", "B": "E"})

    def test_small_reconstructible_difference(self):
        self.assertFalse(signed_sums(([1.0] * 10, [2.0] * 4 + [1.0] * 6)))
        self.assertTrue(signed_sums(([1.0] * 10, [2.0] * 5 + [1.0] * 5)))
        # Каждая граница сама по себе имеет опору, но разность выдает один месяц
        sample = dict(n=10, support=(10, 10, 10))
        a, b = np.arange(10.0) + 1, np.arange(10.0) + 2
        with patch("r152.results.astra.disclosure.endpoints",
                   side_effect=[(a, b), (a + np.eye(10)[0], b * 3)]):
            self.assertFalse(intervals_safe([1.0] * 10, {6: sample, 3: sample}))


if __name__ == "__main__":
    unittest.main()
