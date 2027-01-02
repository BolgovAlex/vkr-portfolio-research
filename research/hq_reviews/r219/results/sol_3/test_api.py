from fractions import Fraction
from unittest import TestCase
from unittest.mock import patch

from api import _book, _first_returns, feed, study


def path_ranks(net, discount, scale):
    gross = tuple(value / factor for value, factor in zip(net, discount, strict=True))
    rounded_net = tuple(round(value * scale) for value in net)
    rounded_gross = tuple(round(value * scale) for value in gross)
    return feed.ranks(rounded_net), feed.ranks(rounded_gross)


class ExpensesTests(TestCase):
    def test_return_due_to_cumulative_cost_on_cash_month(self):
        net = tuple(map(Fraction, (100, 98, 99)))
        discount = (Fraction(1), Fraction(99, 100), Fraction(99, 100))
        net_ranks, gross_ranks = path_ranks(net, discount, 100)
        book = _book(net_ranks, gross_ranks, (1, 0), (1, 2))
        self.assertEqual(book["net"], {"below": 2, "longest": 2, "open": 1})
        self.assertEqual(book["gross"], {"below": 1, "longest": 1, "open": 0})
        self.assertEqual((book["net_only"], book["gross_only"], book["net_only_cash"]), (1, 0, 1))
        self.assertEqual((book["below_ready"], book["below_cash"]), (1, 1))
        self.assertEqual(book["horizons"]["2"], {"eligible": 1, "no_return_net": 1, "no_return_gross": 0})

    def test_rounding_can_split_a_net_tie(self):
        net = (Fraction(99), Fraction("100.5"), Fraction("100.44"))
        discount = (Fraction(1), Fraction("0.9997"), Fraction("0.9997"))
        gross = tuple(n / d for n, d in zip(net, discount, strict=True))
        before = _book(feed.ranks(net), feed.ranks(gross), (1, 0), (1,))
        self.assertEqual((before["net"]["below"], before["gross"]["below"], before["gross_only"]), (1, 1, 0))

        net_ranks, gross_ranks = path_ranks(net, discount, 1)
        rounded = _book(net_ranks, gross_ranks, (1, 0), (1,))
        self.assertEqual((rounded["net"]["below"], rounded["gross"]["below"], rounded["gross_only"]), (0, 1, 1))
        self.assertEqual(rounded["horizons"]["1"], {"eligible": 2, "no_return_net": 0, "no_return_gross": 1})
        with self.assertRaisesRegex(ValueError, "^STOP"):
            _book((0, 1), (1, 0), (1,), (1,))

    def test_touch_within_horizon_then_open_undercut(self):
        levels = (5, 4, 5, 3)
        self.assertEqual(_first_returns(levels), [2, 2, None, None])
        book = _book(levels, levels, (1, 1, 0), (2,))
        self.assertEqual(book["net"], {"below": 2, "longest": 1, "open": 1})
        self.assertEqual(book["horizons"]["2"], {"eligible": 2, "no_return_net": 0, "no_return_gross": 0})

    def test_study_scope_and_complete_horizons(self):
        months = feed.MONTHS
        flat = (0,) * (months + 1)
        ready = (1,) * 205 + (0,) * 65
        net = dict.fromkeys(feed.BOOKS, flat)
        net["H"] = tuple(range(months, -1, -1))
        c = {"id": "STRICT", "months": months, "ready": ready, "net": net,
             "gross": dict.fromkeys(feed.BOOKS, flat)}

        with patch.object(feed, "cases", return_value=(c,)):
            report = study()
        self.assertEqual(set(report), {"cases", "summary", "panel"})
        self.assertEqual(set(report["cases"]), {"STRICT"})
        result = report["cases"]["STRICT"]
        self.assertEqual((result["status"], result["n"]), ("OK", months))
        self.assertEqual(result["pairs"]["H-M"], {"below_sign": 1, "gross_sign": 0})
        h_book = result["books"]["H"]
        self.assertEqual((h_book["net_only"], h_book["net_only_cash"]), (270, 65))
        for horizon, eligible in ((12, 259), (36, 235), (60, 211)):
            self.assertEqual(h_book["horizons"][str(horizon)],
                             {"eligible": eligible, "no_return_net": eligible, "no_return_gross": 0})
        self.assertEqual(len(report["panel"]["rows"]), 4)
        self.assertTrue(all(len(row) == len(report["panel"]["columns"]) == 6 for row in report["panel"]["rows"]))
