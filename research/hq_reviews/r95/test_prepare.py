"""Перенос границы декабря и отдельный контроль входов"""

import unittest

from prepare import account, check_starts, dates, reserve


class TestArchive(unittest.TestCase):
    def test_december(self):
        days = ["2019-12-31"] + [f"2020-{i:02}-23" for i in range(1, 13)] + ["2020-12-31"]
        self.assertEqual(dates("2020", days)[-2:], ["2020-11-23", "2020-12-31"])
        for bad in (days[:-1], days[:3] + days[4:], days + [days[-1]]):
            with self.assertRaises(ValueError):
                dates("2020", bad)

    def test_limits(self):
        orders = [
            dict(submitted_signed="2", limit_usd="50.25", execution="a", side="BUY"),
            dict(submitted_signed="-5", limit_usd="3.1", execution="a", side="SELL"),
        ]
        self.assertEqual(reserve(orders), 100.5)
        orders[0]["side"] = "SELL"
        with self.assertRaises(ValueError):
            reserve(orders)

    def test_money(self):
        row = dict(
            year="2020",
            model="B",
            date="a",
            nav_usd="100",
            settled_cash_usd="20",
            unsettled_sales_usd="10",
            dividend_receivables_usd="1",
            marked_positions_usd="69",
        )
        self.assertEqual(account(row)[0], 100)
        with self.assertRaises(ValueError):
            account(dict(row, settled_cash_usd="21"))

    def test_bad_draw(self):
        with self.assertRaises(ValueError):
            check_starts([dict(block=6, draw=0, starts="1 12")])
