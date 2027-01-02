"""Авторские проверки сроков, касания и правого края на синтетике"""

from fractions import Fraction
from itertools import product
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r219 import feed
from r219.results.sol_1.api import _durations, _first_waits, relative


class TestRelative(unittest.TestCase):
    def test_equal_level_and_open_run(self):
        row = _durations((2, 4, 3, 4, 1, 5, 3), (1, 2, 7))
        self.assertEqual((row["below"], row["longest"], row["open"]), (3, 1, 1))
        self.assertEqual((row["behind"], row["tied"], row["ahead"]), (1, 0, 5))
        self.assertEqual((row["finish_sign"], row["ahead_but_below"]), (1, 2))
        self.assertEqual(row["horizons"]["1"], {"eligible": 6, "no_return": 3})
        self.assertEqual(row["horizons"]["2"], {"eligible": 5, "no_return": 0})
        self.assertEqual(row["horizons"]["7"], {"eligible": 0, "no_return": 0})

        tail = _durations((0, 1, 2, 1, 1, 0), (1, 2))
        self.assertEqual((tail["below"], tail["longest"], tail["open"]), (3, 3, 1))
        self.assertEqual(_first_waits((0, 1, 2, 1, 1, 0))[3], 1)

    def test_stack_agrees_with_search_on_short_paths(self):
        for path in product(range(3), repeat=5):
            direct = [
                next((j - i for j in range(i + 1, len(path)) if path[j] >= path[i]), None)
                for i in range(len(path))
            ]
            self.assertEqual(_first_waits(path), direct)

    def test_full_horizon_denominators_and_a_missing_pair(self):
        c = dict(months=feed.MONTHS, relative={"H-M": [0] * (feed.MONTHS + 1)})
        result = relative(c)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["pairs"]["B-M"]["status"], "UNKNOWN")
        row = result["pairs"]["H-M"]
        self.assertEqual((row["ahead"], row["tied"], row["behind"]), (0, 270, 0))
        for h, n in ((12, 259), (36, 235), (60, 211)):
            self.assertEqual(row["horizons"][str(h)], {"eligible": n, "no_return": 0})

    def test_fast_absolute_returns_can_leave_relative_wait_open(self):
        fast = ((100, 90, 100, 100), (100, 95, 110, 120))
        slow = ((100, 90, 95, 100), (100, 95, 90, 100))
        self.assertEqual([_first_waits(feed.ranks(s))[0] for s in fast], [2, 2])
        self.assertEqual([_first_waits(feed.ranks(s))[0] for s in slow], [3, 3])

        def ratio_wait(pair):
            ranks = feed.ranks(tuple(Fraction(l, r) for l, r in zip(*pair, strict=True)))
            return _first_waits(ranks)[0]

        self.assertIsNone(ratio_wait(fast))
        self.assertEqual(ratio_wait(slow), 2)


if __name__ == "__main__":
    unittest.main()
