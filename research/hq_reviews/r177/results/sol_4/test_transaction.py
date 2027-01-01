"""Авторские проверки допуска пакета и подтверждений R177"""

from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r177 import feed
from r177.results.sol_4.api import study, transact


class TestTransaction(unittest.TestCase):
    def setUp(self):
        self.state, self.prices = feed.opening(feed.prev.first(80), True)

    def test_primary_and_release_on_sixteen_packages(self):
        self.assertEqual(
            study(),
            dict(
                primary_filled=[(80, 80, 80, 64), (40, 80, 80, 64), (0, 80, 80, 64)],
                primary_debit=[30_430_400_000, 26_426_400_000, 22_422_400_000],
                primary_fee=[30_400_000, 26_400_000, 22_400_000],
                min_release=4_004_000_000,
                max_release=4_044_040_000,
            ),
        )

    def test_half_targets_first_positive_and_rounds_down(self):
        before = deepcopy((self.state, self.prices))
        for submitted, filled in ((1, 0), (5, 2)):
            with self.subTest(submitted=submitted):
                result = transact(self.state, self.prices, 100, (0, submitted, 7, 9), "half")
                self.assertEqual(result["filled"], (0, filled, 7, 9))
                self.assertEqual(result["rows"], [
                    dict(name="K", submitted=submitted, filled=filled, fee=filled * 101_000),
                    dict(name="L", submitted=7, filled=7, fee=707_000),
                    dict(name="M", submitted=9, filled=9, fee=909_000),
                ])
                self.assertEqual(
                    result["state"]["cash"], self.state["cash"] - (filled + 7 + 9) * 101_101_000,
                )
                self.assertEqual(result["state"]["due"], self.state["due"])
                self.assertEqual((self.state, self.prices), before)

    def test_complete_plan_must_pass_before_first_confirmation(self):
        before = deepcopy(self.state)
        admitted = (80, 80, 80, 64)
        self.assertEqual(transact(self.state, self.prices, 0, admitted, "full")["filled"], admitted)
        excessive = (80, 80, 80, 65)
        self.assertGreater(self.state["cash"], 305 * 100_100_000)
        with patch.object(feed, "confirm") as confirmation:
            for mode in feed.MODES:
                with self.subTest(mode=mode), self.assertRaises(ValueError):
                    transact(self.state, self.prices, 0, excessive, mode)
            confirmation.assert_not_called()
        self.assertEqual(self.state, before)

    def test_receivable_cannot_fund_submission_even_if_first_rejected(self):
        state, prices = feed.opening(feed.prev.first(40), False)
        complete_cost = 319 * 100_100_000
        self.assertLess(state["cash"], complete_cost)
        self.assertGreater(state["cash"] + sum(state["due"].values()), complete_cost)
        with patch.object(feed, "confirm") as confirmation, self.assertRaises(ValueError):
            transact(state, prices, 0, (80, 80, 80, 79), "reject")
        confirmation.assert_not_called()

    def test_no_submission_has_no_report(self):
        qty = (0, 0, 0, 0)
        with patch.object(feed, "confirm") as confirmation:
            for mode in feed.MODES:
                with self.subTest(mode=mode):
                    self.assertEqual(
                        transact(self.state, self.prices, 0, qty, mode),
                        dict(state=self.state, filled=qty, rows=[]),
                    )
            confirmation.assert_not_called()
        with self.assertRaises(ValueError):
            transact(self.state, self.prices, 0, (True, 0, 0, 0), "full")
        with self.assertRaises(ValueError):
            transact(self.state, self.prices, 0, (0, 0, 0, 80), "half")


if __name__ == "__main__":
    unittest.main()
