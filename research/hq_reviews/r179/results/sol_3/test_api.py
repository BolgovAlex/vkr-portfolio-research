"""Авторские проверки дневных проводок и декабрьской границы"""

from dataclasses import replace
from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r179 import feed
from r179.results.sol_3.api import cashflows, study


def balance(day, cash, pending, rights, equity):
    cash, pending, rights, equity = map(Q, (cash, pending, rights, equity))
    return feed.Balance(day, cash, pending, rights, equity, cash + pending + rights + equity)


def example():
    opening = balance("2020-06-10", 5000, 400, 50, 6000)
    middle = balance("2020-06-11", "4129.70", "2299.40", 40, 5000)
    ending = balance("2020-06-12", "6429.10", 0, 40, 5000)
    deals = (
        feed.Deal("S", middle.date, -2, Q(1100), Q(1000), -2, Q(1000), Q("0.60")),
        feed.Deal("P", middle.date, 1, Q(900), Q(1000), 1, Q(1000), Q("0.30")),
        feed.Deal("N", ending.date, 1, Q(900), Q(900), 0, None, Q(0)),
    )
    return feed.Period(
        feed.Snapshot("H", opening.date, opening, ()),
        deals,
        (
            feed.Day(middle, Q(0), Q(20), Q("0.90"), Q(0)),
            feed.Day(ending, Q(0), Q(0), Q(0), Q(0)),
        ),
    )


class CashflowTests(unittest.TestCase):
    def test_accrual_and_net_outflow_on_the_same_day(self):
        period = example()
        result = cashflows(period)
        first, second = result["rows"]
        self.assertEqual(first["earned_usd"], "20.000000")
        self.assertEqual(first["paid_net_usd"], "30.000000")
        self.assertEqual(first["net_sales_usd"], "1999.400000")
        self.assertEqual(first["settled_sales_net_usd"], "100.000000")
        self.assertEqual(first["buy_debit_usd"], "1000.300000")
        self.assertEqual(first["cash_change_usd"], "-870.300000")
        self.assertEqual(first["rights_usd"], "40.000000")
        self.assertEqual(period.days[0].closing.nav - period.snap.opening.nav, Q("19.10"))
        self.assertEqual(second["settled_sales_net_usd"], "2299.400000")
        self.assertEqual(second["cumulative"]["settled_sales_net_usd"], "2399.400000")
        self.assertEqual((first["phase"], second["phase"]), ("MODEL", "PLAN_CLOSE_3"))
        self.assertEqual(result["cash_residual_usd"], "0.000000")
        self.assertEqual(result["credit_timing"], "UNKNOWN")

    def test_offsetting_cash_discrepancies_do_not_pass(self):
        period = example()
        first, second = period.days
        altered = replace(first.closing, cash=first.closing.cash + 1, nav=first.closing.nav + 1)
        result = cashflows(replace(period, days=(replace(first, closing=altered), second)))
        self.assertEqual([row["cash_residual_usd"] for row in result["rows"]],
                         ["1.000000", "-1.000000"])
        self.assertEqual(result["cash_residual_usd"], "0.000000")
        self.assertEqual(result["residual_closes"], 2)
        self.assertEqual(result["cash_status"], "STOP")

    def test_wait_tie_keeps_first_close(self):
        period = example()
        first, second = period.days
        tied = replace(second, closing=replace(first.closing, date=second.date))
        result = cashflows(replace(period, days=(first, tied)))
        self.assertEqual(result["peak_date"], first.date)
        self.assertEqual(result["peak_wait_usd"], "2339.400000")

    def test_archive_peak_counts_and_december_carry(self):
        result = study()
        annual = result["annual"]
        self.assertEqual(len(result["cases"]), 36)
        for book, rights, closing in (("H", 243, "158.790000"), ("B", 212, "0.000000"),
                                      ("M", 243, "164.890000")):
            with self.subTest(book=book):
                row = annual[book]
                self.assertEqual((row["transitions"], row["rights_closes"]), (252, rights))
                self.assertEqual(row["cash_status"], "OK")
                self.assertEqual(row["closing"]["pending_usd"], "0.000000")
                december = row["december_rights"]
                self.assertEqual(december["closing_usd"], closing)
                self.assertEqual(Q(december["opening_usd"]) + Q(december["earned_usd"])
                                 - Q(december["paid_net_usd"]), Q(closing))
        self.assertEqual(annual["B"]["peak_wait_usd"], "66857.596007")
        self.assertEqual(annual["B"]["peak_date"], "2020-12-03")
        self.assertEqual(annual["B"]["peak"]["cash_usd"], "1613.137807")
        self.assertEqual(annual["B"]["peak"]["cash_with_wait_usd"], "68470.733814")


if __name__ == "__main__":
    unittest.main()
