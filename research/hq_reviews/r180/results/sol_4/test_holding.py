"""Авторские проверки остатка и цены равенства R180"""

from dataclasses import replace
from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r180 import feed
from r180.results.sol_4.api import _threshold, holding, study, threshold


class TestHolding(unittest.TestCase):
    def test_published_shares_and_repeat_attempts(self):
        result = study()
        self.assertEqual(tuple(result["books"]), feed.KEYS)
        self.assertEqual([x["pair"] for x in result["cases"]], ["H-M1", "H-M3", "H-M10"])
        self.assertEqual([result["books"][b]["shares"] for b in feed.KEYS], [0, 0, 9, 24])
        for book, pre, qty, total, last_fill in (
            ("M3", 3, 9, 162, "2017-10-02"), ("M10", 8, 24, 432, "2017-08-01"),
        ):
            with self.subTest(book=book):
                row = result["books"][book]
                self.assertEqual((row["shares_before_split"], row["shares_after_split"]), (pre, qty))
                self.assertEqual((row["refused_sales"], row["refused_sale_shares"]), (18, total))
                self.assertEqual((row["refused_before_valuation"], row["refused_from_valuation"]), (3, 15))
                self.assertEqual(row["first_refusal"], "2017-11-01")
                self.assertEqual(row["last_refusal"], "2019-04-01")
                self.assertEqual(row["last_fill"], last_fill)
                self.assertEqual(row["valuation_start"], "2018-01-03")
                self.assertEqual(row["held_signals_from_valuation"], 15)
                attempts = [x for x in row["orders"] if x["filled"] == 0]
                self.assertTrue(all(x["closing_shares"] == qty for x in attempts))
                self.assertTrue(all(x["fill_price_usd"] is None for x in attempts))

    def test_rejects_double_split_and_unproven_terminal_composition(self):
        book = feed.book("M3")
        with self.assertRaises(ValueError):
            holding(replace(book, evidence=dict(book.evidence, issuer_split_new_for_old=9)))

        signal = max(book.decisions)
        original = book.decisions[signal]
        after = original["after_trade"]
        broken = dict(after, positions=dict(after["positions"], OTHER="1"))
        with self.assertRaises(ValueError):
            holding(replace(book, decisions={**book.decisions, signal: dict(original, after_trade=broken)}))

    def test_exact_published_ties_and_full_reconciliation(self):
        expected = {
            "M1": ("NONE", None, "-51.177220"),
            "M3": ("POINT", [485185057, 450000], "4523.841140"),
            "M10": ("POINT", [258797819, 600000], "-3461.047240"),
        }
        for p in feed.cases():
            with self.subTest(pair=p.key):
                t = threshold(p)
                self.assertEqual((t["kind"], t["price"], t["full_usd"]), expected[p.m.key])
                full = Fraction(t["full_usd"])
                mark = Fraction(t["mark_usd"])
                base = Fraction(t["other_nav_diff_usd"])
                self.assertEqual(full, base + t["shares_diff"] * mark)
                if t["price"] is not None:
                    self.assertEqual(base + t["shares_diff"] * Fraction(*t["price"]), 0)

    def test_zero_and_negative_tie_prices(self):
        p = feed.pair("M3")
        mark = Fraction(p.h.evidence["last_added_close_usd"])

        def terminal(book, cash, qty):
            equity = qty * mark
            end = replace(book.end, cash=Fraction(cash), sales=Fraction(0), rights=Fraction(0),
                          equity=equity, nav=cash + equity)
            return replace(book, daily=(*book.daily[:-1], end))

        h = terminal(p.h, 100, 0)
        m = terminal(p.m, 100, 9)
        zero = _threshold(replace(p, h=h, m=m), 0, 9)
        self.assertEqual((zero["kind"], zero["price"]), ("POINT", [0, 1]))
        below_zero = _threshold(replace(p, h=terminal(h, 99, 0), m=m), 0, 9)
        self.assertEqual((below_zero["kind"], below_zero["price"], below_zero["reason"]),
                         ("NONE", None, "NEGATIVE_TIE_PRICE"))
        same = _threshold(replace(p, h=h, m=terminal(m, 100, 0)), 0, 0)
        self.assertEqual((same["kind"], same["price"]), ("ALL", None))


if __name__ == "__main__":
    unittest.main()
