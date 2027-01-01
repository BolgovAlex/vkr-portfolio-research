"""Вымышленные прогнозы и календарь без частного входа"""

import math
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r168 import feed
from r168.results.astra import api, support


def entry(h, b, y) -> dict:
    return dict(samples=feed.laws(h, b), y=y)


def calendar():
    rows = []
    for day in range(270):
        ready = not (day < 260 and day % 4 == 0)
        books = {}
        for j, k in enumerate(feed.BOOKS):
            if ready:
                y = {1: -0.05, 2: math.nextafter(-0.05, 0)}.get(day, 0.0)
                books[k] = entry([-0.02], [0.03 + j / 1000], y)
            else:
                books[k] = dict(samples=None, y=-0.1)
        rows.append(dict(day=day, ready=ready, books=books))
    return rows


class ScoreTests(unittest.TestCase):
    def test_worse_b_better_mix(self):
        score = api._month(entry([-0.02], [0.03], 0))
        self.assertAlmostEqual(score["pure"], -0.01)
        self.assertAlmostEqual(score["diversity"], 0.0125)
        self.assertAlmostEqual(score["gain"], 0.0075)
        self.assertAlmostEqual(score["vs_b"], 0.0175)

    def test_repeated_values_and_outside_fact(self):
        h, b = (-0.1, -0.1, 0.2), (-0.1, 0.2, 0.2)
        for y in (-0.2, -0.1, 0.0, 0.2, 0.3):
            score = api._month(entry(h, b, y))
            self.assertAlmostEqual(score["diversity"], 0.3 / 36)
            self.assertAlmostEqual(score["gain"] - score["vs_b"], score["pure"])
        equal = api._month(entry([0.0], [0.0], 0.0))
        self.assertTrue(all(v == 0 for v in equal.values()))

    def test_mixture_is_not_average_scenario(self):
        bad = entry([-0.02], [0.03], 0)
        bad["samples"]["MIX"] = (0.005, 0.005)
        with self.assertRaisesRegex(ValueError, "кратности"):
            api._month(bad)

    def test_calendar_and_main_count(self):
        rows = calendar()
        with patch.object(feed, "interval", wraps=feed.interval) as intervals:
            result = api.distribution(rows)
        self.assertEqual((result["calendar"], result["active"], result["events"]), (270, 205, 1))
        self.assertEqual([call.args[1] for call in intervals.call_args_list], [6, 3, 12])
        values = intervals.call_args_list[0].args[0]
        self.assertEqual([v is not None for v in values], [r["ready"] for r in rows])
        # Из 205 активных месяцев в двух факт левее обоих прогнозов
        expected = round(10000 * (203 * 0.0075 - 2 * 0.0125) / 205, 6)
        self.assertEqual(result["books"]["M"]["gain"], expected)
        self.assertEqual(result["decision"], "CANDIDATE")
        for interval in result["blocks"].values():
            self.assertEqual(interval["mean"], expected)

    def test_decision_before_rounding(self):
        tiny = dict(mean=0.01, low=1e-12)
        self.assertEqual(support._bp(tiny["low"]), 0)
        self.assertEqual(support._decision(tiny, True), "CANDIDATE")
        self.assertEqual(support._decision(tiny, False), "UNKNOWN")
        for stats in (dict(mean=0, low=-0.01), dict(mean=0.01, low=0)):
            self.assertEqual(support._decision(stats, True), "NOT_ESTABLISHED")

    def test_support_threshold_and_recoverable_difference(self):
        baseline = np.ones(205)
        neighbor = baseline.copy()
        neighbor[:4] += 0.1
        seen = [baseline]
        self.assertFalse(support._admit([neighbor], seen))
        self.assertEqual(len(seen), 1)
        neighbor[4] += 0.1
        self.assertTrue(support._admit([neighbor], seen))
        self.assertFalse(support._enough(np.full(205, feed.EPS)))
        self.assertFalse(support._admit([baseline, baseline + np.eye(1, 205)[0]], []))

    def test_sparse_primary_endpoint_prevents_decision(self):
        original = feed.interval

        def sparse(values, length):
            stats = original(values, length)
            if length == 6:
                return dict(stats, support=(205, 4, 205))
            return stats

        with patch.object(feed, "interval", side_effect=sparse):
            result = api.distribution(calendar())
        self.assertEqual(result["decision"], "UNKNOWN")
        self.assertIsNone(result["blocks"]["6"]["low"])
        self.assertIsNone(result["blocks"]["6"]["high"])
        self.assertGreater(result["blocks"]["3"]["low"], 0)

    def test_sparse_gain_hidden_everywhere(self):
        rows = calendar()
        for row in rows:
            if row["ready"] and row["day"] > 5:
                row["books"]["M"] = entry([0], [0], 0)
        report = api.distribution(rows)
        self.assertEqual(report["decision"], "UNKNOWN")
        self.assertTrue(all(v is None for v in report["books"]["M"].values()))
        self.assertTrue(all(v is None for b in report["blocks"].values() for v in b.values()))


if __name__ == "__main__":
    unittest.main()
