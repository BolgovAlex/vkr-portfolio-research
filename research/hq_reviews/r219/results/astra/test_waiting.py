"""Искусственные проверки первого возврата и достижимости границ"""

from itertools import product
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r219 import feed
from r219.results.astra.api import _horizon, _possible, _waits, waiting


class TestWaiting(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("R219_DATA"), "Нужен разрешенный вход")
    def test_aggregate_counts(self):
        c, = feed.cases()
        result = waiting(c)
        expected = {"H": 18, "B": 19, "M": 17, "E": 17}
        for key in feed.BOOKS:
            levels = c["net"][key]
            horizons = result["books"][key]["horizons"]
            self.assertEqual(horizons["12"]["no_return"], expected[key])
            for h in feed.HORIZONS:
                # Полный прямой поиск, проверяются только общие счетчики
                no_return = upper = end_below = fell_again = 0
                for i in range(feed.MONTHS):
                    last = min(i + h, feed.MONTHS)
                    returned = any(levels[j] >= levels[i] for j in range(i + 1, last + 1))
                    upper += not returned
                    if i + h <= feed.MONTHS:
                        no_return += not returned
                        end_below += levels[last] < levels[i]
                        fell_again += returned and levels[last] < levels[i]
                self.assertEqual(horizons[str(h)], {
                    "eligible": feed.MONTHS - h + 1, "no_return": no_return,
                    "end_below": end_below, "fell_again": fell_again,
                    "lower": no_return, "upper": upper,
                })

    def test_equal_level_and_second_decline(self):
        x = [10, 10, 9, 10, 8, 7]
        waits = _waits(x)
        self.assertEqual(waits, [1, 2, 1, None, None])
        self.assertEqual(_horizon(x, waits, 2), {
            "eligible": 4, "no_return": 1, "end_below": 3,
            "fell_again": 2, "lower": 1, "upper": 2,
        })

    def test_censoring_and_all_completions(self):
        x = [9, 8, 7, 6, 6]
        row = _horizon(x, _waits(x), 4)
        self.assertEqual((row["eligible"], row["lower"], row["upper"]), (1, 1, 3))
        # Считаем только исходные четыре входа и допускаем одну цену продолжения
        counts = set()
        for value in (6, 7, 8):
            w = _waits(x + [value] * 3)
            counts.add(sum(t is None or t > 4 for t in w[:4]))
        self.assertEqual(counts, {1, 2, 3})
        self.assertEqual(_possible(row, {"lower": 2, "upper": 2}), [-1, 0, 1])
        self.assertEqual(_possible(row, {"lower": 3, "upper": 4}), [-1, 0])

    def test_short_paths(self):
        for x in product((1, 2, 3), repeat=6):
            expected = [next((j - i for j in range(i + 1, 6) if x[j] >= x[i]), None)
                        for i in range(5)]
            self.assertEqual(_waits(x), expected)
            for h in range(1, 6):
                row = _horizon(x, expected, h)
                self.assertEqual(row["no_return"],
                                 sum(max(x[i + 1:i + h + 1]) < x[i] for i in range(6 - h)))
                self.assertEqual(row["end_below"], row["no_return"] + row["fell_again"])

    def test_no_return_by_horizon_is_permanent_for_that_horizon(self):
        x = [5, 4, 3, 5]
        result = _horizon(x, _waits(x), 2)
        self.assertEqual(result["no_return"], 1)
        self.assertEqual(result["lower"], result["upper"])
        self.assertEqual(_horizon(x, _waits(x), 3)["no_return"], 0)
