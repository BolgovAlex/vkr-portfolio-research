"""Авторские проверки исполнения R179"""

from dataclasses import replace
from fractions import Fraction
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r179 import feed
from r179.results.sol_4.api import _top, execution, study


def _toy_period():
    signal, close = "2020-03-31", "2020-04-01"
    mark = Fraction(10)
    submit_sell = feed.Decision("Z", 4, mark, "CELL", 0, -4, -4, Fraction(8))
    submit_buy = feed.Decision("A", 0, mark, "CELL", 5, 5, 5, mark)
    sale = feed.Deal("Z", close, -4, mark, Fraction(8), -2, Fraction(9), Fraction(54, 10000))
    reject = feed.Deal("A", close, 5, mark, mark, 0, None, Fraction(0))
    opening = feed.Balance(signal, Fraction(100), Fraction(0), Fraction(0), Fraction(40), Fraction(140))
    day = feed.Day(replace(opening, date=close), Fraction(0), Fraction(0), sale.fee, Fraction(0))
    snap = feed.Snapshot("H", signal, opening, (submit_sell, submit_buy))
    return feed.Period(snap, (sale, reject), (day,))


class TestExecution(unittest.TestCase):
    def test_sell_below_mark_and_full_refusal(self):
        report = execution(_toy_period())
        sale, reject = report["rows"]
        self.assertEqual((sale["security"], reject["security"]), ("Z", "A"))
        self.assertEqual((sale["order"], sale["fill"], sale["unfilled"]), (-4, -2, -2))
        self.assertEqual((sale["gap_usd"], sale["gap_bp"]), ("2.000000", "1000.00000000"))
        self.assertEqual((sale["fee_usd"], sale["fee_bp"]), ("0.005400", "2.70000000"))
        self.assertEqual(reject["unfilled"], 5)
        for key in ("price_usd", "gap_usd", "gap_bp", "fee_bp"):
            self.assertIsNone(reject[key])
        self.assertEqual(reject["fee_usd"], "0.000000")
        self.assertEqual(report["buys"]["bp_status"], "UNKNOWN")
        self.assertIsNone(report["buys"]["gap_bp"])
        self.assertEqual(report["buys"]["unfilled_pct"], "100.00000000")
        self.assertEqual(
            [report["all"][k] for k in ("submitted", "filled", "rejected", "mark_usd", "unfilled_mark_usd")],
            [2, 1, 1, "20.000000", "70.000000"],
        )

    def test_invalid_key_or_fill_is_rejected(self):
        p = _toy_period()
        sale, reject = p.trades
        for trades in ((sale,), (sale, sale), (replace(sale, fill=2), reject),
                       (sale, replace(reject, price=Fraction(10)))):
            with self.subTest(trades=trades), self.assertRaises(ValueError):
                execution(replace(p, trades=trades))

    def test_ranking_compares_exact_values_then_date_and_security(self):
        sale = _toy_period().trades[0]
        later = replace(sale, execution="2020-04-02", security="A")
        earlier = replace(sale, security="A")
        precise = replace(sale, security="B", price=sale.price - Fraction(1, 10**12))
        ranked = _top(
            [("2020-03-31", d) for d in (later, sale, precise, earlier)],
            lambda d: d.fill * (d.price - d.mark),
        )
        self.assertEqual([row["security"] for row in ranked], ["B", "A", "Z"])
        self.assertTrue(all(row["execution"] == "2020-04-01" for row in ranked))

    def test_calendar_dependency_uses_outcome_date(self):
        p = feed.period("B", "2020-05-29")
        result = execution(p)
        self.assertEqual(result["phase"], "PLAN_CLOSE_3")
        self.assertTrue(result["rows"])
        self.assertTrue(all(row["phase"] == "MODEL" for row in result["rows"]))

    def test_published_totals_and_maxima(self):
        result = study()
        self.assertEqual(len(result["cases"]), 36)
        annual = result["annual"]
        self.assertEqual(sum(r["all"]["submitted"] for r in annual.values()), 431)
        self.assertEqual(sum(r["all"]["filled"] for r in annual.values()), 409)
        self.assertEqual(sum(r["all"]["rejected"] for r in annual.values()), 22)
        self.assertEqual(
            [annual[b]["all"]["fee_usd"] for b in feed.BOOKS],
            ["183.379530", "267.261186", "191.061897"],
        )
        self.assertTrue(all(r["commission_check"]["difference_usd"] == "0.000000" for r in annual.values()))
        self.assertTrue(all(r["commission_check"]["tariff_bp"] == "3.00000000" for r in annual.values()))
        self.assertTrue(all(r["same_worst"] is False for r in annual.values()))
        b = annual["B"]
        self.assertEqual(b["all"]["gap_bp"], "-39.14533012")
        self.assertEqual(b["all"]["unfilled_mark_usd"], "60380.440000")
        self.assertEqual(b["all"]["unfilled_pct"], "6.35326486")
        self.assertEqual(b["top_gap_usd"][0]["gap_usd"], "391.590000")
        self.assertEqual(b["top_gap_bp"][0]["gap_bp"], "434.23042032")


if __name__ == "__main__":
    unittest.main()
