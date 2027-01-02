"""Авторские проверки общего календаря и полосы у порога на синтетике"""

from math import comb
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r217 import feed
from r217.results.sol_1.api import _count, _one_break_selections


def _toy(log=None, turn=None):
    n = 6
    c = dict(books={book: dict(log=[0] * n, turn=[0] * n) for book in feed.BOOKS})
    if log is not None:
        c["books"]["H"]["log"] = log
    if turn is not None:
        c["books"]["H"]["turn"] = turn
    return c


class TestGrowth(unittest.TestCase):
    def test_calendar_key_counts_and_artificial_split(self):
        self.assertEqual(comb(22 + 6, 6), feed.N)
        self.assertEqual(feed.N, 376_740)
        breaks = _one_break_selections(feed.MONTHS, feed.WIDTH)
        self.assertEqual(len(breaks), 23)
        self.assertIn(feed.CALENDAR, breaks)

        months = [-4, 0, 1, 0, 0, 0, 0, -4]
        log = [sum(months[i:i + 3]) * (feed.UNIT // 50) for i in range(6)]
        result = _count(_toy(log), 8, 3)
        self.assertEqual((result["n"], result["one_break_n"]), (6, 3))
        hm = result["pairs"]["H-M"]
        self.assertEqual(hm["net"], {"negative": 5, "zero": 0, "positive": 1})
        self.assertEqual(hm["one_break"]["net"], {"negative": 3, "zero": 0, "positive": 0})
        self.assertEqual(hm["growth_by_turn"]["positive"]["negative"], 1)
        self.assertEqual(hm["joint"]["strict_with_full_path_dd"], 1)
        self.assertEqual(hm["one_break"]["joint"]["strict"], 0)

    def test_exact_equalities_are_separate_from_the_tolerance_band(self):
        for offset, hit in ((0, 6), (feed.TOL, 0)):
            c = _toy([feed.DELTA + offset] * 6, [feed.LIMIT - offset] * 6)
            row = _count(c, 8, 3)["pairs"]["H-M"]
            self.assertEqual(row["growth_by_turn"]["zero"]["zero"], 6)
            self.assertEqual(row["joint"]["strict"], 0)
            self.assertEqual(row["joint"]["boundary"], 6)
            self.assertEqual(row["exact_threshold"], {"growth": hit, "turn": hit})

        offset = feed.TOL + 1
        c = _toy()
        c["books"]["B"].update(log=[feed.DELTA + offset] * 6, turn=[feed.LIMIT - offset] * 6)
        row = _count(c, 8, 3)["pairs"]["B-M"]
        self.assertEqual(row["joint"]["strict"], 6)
        self.assertEqual(row["joint"]["strict_with_full_path_dd"], 0)
        self.assertEqual(row["full_path_dd"], "FAIL")

    def test_missing_book_is_unknown_and_other_pairs_are_kept(self):
        c = _toy()
        del c["books"]["E"]
        result = _count(c, 8, 3)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["pairs"]["H-E"]["status"], "UNKNOWN")
        self.assertEqual(result["pairs"]["H-M"]["net"]["zero"], 6)


if __name__ == "__main__":
    unittest.main()
