import sys
import unittest
from dataclasses import replace
from decimal import Decimal as D
from fractions import Fraction as F
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r194 import feed
from r194.results.sol_1.api import regret


def synthetic(b_step=F(0)):
    stamps = [f"{year}-12-31" for year in range(1996, 2019)] + ["2019-06-28"]
    return {
        book: tuple(
            feed.Mark(day, min(i * 12, 270), 0, F(100_000) + (b_step if book == "B" and i >= 2 else 0), F(0))
            for i, day in enumerate(stamps)
        )
        for book in feed.BOOKS
    }


class RegretTest(unittest.TestCase):
    def test_exact_ties_are_not_solo_wins(self):
        result = regret(synthetic())
        year = result["years"]["1"]
        tail = result["tail"]["1"]
        self.assertEqual(year["winners"], list(feed.BOOKS))
        self.assertEqual(tail["winners"], list(feed.BOOKS))
        self.assertEqual((year["n"], tail["n"], result["june"]["n"]), (22, 253, 23))
        for stats in tail["by_book"].values():
            self.assertEqual((stats["solo"], stats["tied_first"], stats["i"], stats["j"]), (0, 253, 0, 1))
            self.assertEqual(D(stats["worst"]), 0)

    def test_earliest_start_and_small_strict_advantage(self):
        result = regret(synthetic(F(1, 10**16)))
        grid = result["tail"]["1"]
        self.assertEqual(grid["winners"], ["B"])
        h = grid["by_book"]["H"]
        self.assertGreater(D(h["worst"]), 0)
        self.assertEqual((h["i"], h["j"]), (0, 2))
        one_year_h = result["years"]["1"]["by_book"]["H"]
        self.assertEqual((one_year_h["i"], one_year_h["j"]), (1, 2))

    def test_missing_date_and_nonpositive_capital_stop(self):
        books = synthetic()
        path = books["M"]
        books["M"] = path[:-1]
        with self.assertRaisesRegex(ValueError, "^STOP calendar$"):
            regret(books)
        books["M"] = (*path[:-1], replace(path[-1], nav=F(0)))
        with self.assertRaisesRegex(ValueError, "^STOP NAV$"):
            regret(books)

    def test_archived_choice_and_e_sensitivity(self):
        result = regret(feed.books())
        tail = result["tail"]["1"]
        self.assertEqual(tail["winners"], ["H"])
        self.assertEqual(round(D(tail["worst"]), 12), D("0.124118531835"))
        self.assertEqual((tail["by_book"]["H"]["i"], tail["by_book"]["H"]["j"]), (9, 13))
        self.assertEqual(result["years"]["5"]["winners"], ["M"])
        self.assertEqual(result["effect_of_e"]["years_changed_winners"], [1, 2, 3])
        self.assertEqual(result["effect_of_e"]["tail_changed_winners"], [])
        self.assertEqual(result["tail"]["19"]["by_book"]["H"]["solo"], 10)
        self.assertEqual(round(D(result["june"]["worst"]), 12), D("0.091864926876"))


if __name__ == "__main__":
    unittest.main()
