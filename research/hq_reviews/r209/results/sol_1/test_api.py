"""Проверка порога B-H и границы расчета по продаже"""

from fractions import Fraction
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r209 import feed
from r209.results.sol_1.api import witness


def _due(g):
    return g["date"] if g["d"] == 1 else g["settled"]


def _extra(g, book, steps):
    return (10_000 + 3 * g["d"]) * g["qty"].get(book, 0) * steps


class TestWitness(unittest.TestCase):
    def test_yearly_threshold_and_both_cash_books(self):
        c = feed.case(feed.load(), "B-H", "ALL")
        r = witness(c)
        rate = Fraction(1_150_000, 2_991)

        self.assertEqual((r["status"], r["lower_bp"], r["upper_bp"]),
                         ("EXACT", str(rate), str(rate)))
        self.assertEqual(r["price_only"]["threshold_bp"], "160000/2603")
        self.assertEqual((r["at_10"]["price_margin"], r["at_10"]["all_cash"]),
                         (3_250_570_425, "FAIL"))

        cut = "2020-11-30"
        budget = next(s["slack"] for s in c["signals"]["B"] if s["signal"] == cut)
        later_bound = 0
        for g in c["groups"].values():
            if _due(g) > cut:
                before = (g["p"] * rate.numerator - 1) // (10_000 * rate.denominator)
                ticks = min(g["cap"], before)
                later_bound += max(0, _extra(g, "B", ticks) - _extra(g, "H", ticks))
        self.assertEqual(c["delta"] - budget - later_bound, 227_381)

        steps = r["steps"]
        for key, n in steps.items():
            g = c["groups"][key]
            self.assertTrue(0 < n <= g["cap"] and Fraction(10_000 * n, g["p"]) <= rate)
        extra = {
            book: sum(_extra(c["groups"][key], book, n) for key, n in steps.items())
            for book in ("B", "H")
        }
        self.assertEqual(c["delta"] - extra["B"] + extra["H"], -668_374)
        self.assertEqual(r["margin"], -668_374)
        for book in ("B", "H"):
            cash_min = min(
                s["slack"] - sum(
                    _extra(c["groups"][key], book, n)
                    for key, n in steps.items() if _due(c["groups"][key]) <= s["signal"]
                )
                for s in c["signals"][book]
            )
            self.assertEqual(r["min_slack"][book], cash_min)
            self.assertGreaterEqual(cash_min, 0)

    def test_sale_settlement_equality_and_missing_data(self):
        sale = dict(d=-1, p=10_000, cap=2, qty={"B": 1, "H": 3},
                    date="2020-06-11", settled="2020-06-15")
        signals = {
            book: [dict(signal="2020-06-11", slack=0),
                   dict(signal="2020-06-15", slack=slack)]
            for book, slack in (("B", 9_997), ("H", 29_991))
        }
        c = dict(id="TEST", left="B", right="H", delta=-19_994,
                 direction=-1, groups={"sale": sale}, signals=signals)

        r = witness(c)
        self.assertEqual((r["status"], r["upper_bp"], r["steps"]), ("EXACT", "1", {"sale": 1}))
        self.assertEqual(r["min_slack"], {"B": 0, "H": 0})
        self.assertEqual(r["margin"], 0)
        self.assertEqual(r["at_10"]["first_short"], {"B": "2020-06-15", "H": "2020-06-15"})

        signals["B"][1]["slack"] -= 1
        self.assertEqual(witness(c)["status"], "NO_CROSS")
        sale["settled"] = None
        self.assertEqual(witness(c)["reason"], "MISSING_INPUT")
        self.assertEqual(witness(dict(c, delta=0, direction=0))["reason"], "NO_INITIAL_SIGN")


if __name__ == "__main__":
    unittest.main()
