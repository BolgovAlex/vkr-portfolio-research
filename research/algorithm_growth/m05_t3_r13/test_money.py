"""Отрицательные пробы на разобранных записях"""

import unittest
from fractions import Fraction

from money import bind_keys, check_money


def fixture():
    archived = {
        "retained_equity_usd": "5000", "nav_usd": "96010",
        "loss_usd": "3990", "fees_usd": "3",
    }
    reviewed = {
        "rights_accrued_usd": "20", "rights_paid_usd": "10",
        "dividend_receivables_usd": "10", "settled_cash_usd": "90000",
        "unsettled_sales_usd": "1000", "marked_positions_usd": "5000",
        "nav_usd": "96010", "fees_usd": "3", "turnover_usd": "10000",
        "paid_claims": 2, "open_claims": 1, "loss_after_writeoff_usd": "5040",
        "slack_usd": "10", "status": "PASS",
    }
    row = {
        "key": "2018-04-30/0/kelly/base", "settled_cash_usd": "90000",
        "unsettled_sales_usd": "1000", "equity_usd": "5000", "R_usd": "10",
        "nav_usd": "96010", "archive_nav_usd": "96010", "archive_equity_usd": "5000",
        "paid_claims": "2", "open_claims": "1", "fees_usd": "3", "turnover_from_fees_usd": "10000",
        "loss_after_writeoff_usd": "5040", "slack_before_writeoff_usd": "10", "status": "PASS",
    }
    return row, reviewed, archived


class CashAudit(unittest.TestCase):
    def test_partial_writeoff_and_inclusive_loss_limit(self):
        result = check_money(*fixture(), 100_000, 5040, Fraction(3, 10_000))
        self.assertEqual(result["loss_without_writeoff_usd"], "5030")
        self.assertEqual(result["loss_after_writeoff_usd"], "5040")
        self.assertEqual(result["slack_usd"], "0")
        self.assertEqual(result["status"], "PASS")

    def test_cent_moved_from_rights_to_cash_at_same_nav(self):
        row, reviewed, archived = fixture()
        row.update(settled_cash_usd="90000.01", R_usd="9.99")
        with self.assertRaisesRegex(ValueError, "компонент settled_cash_usd"):
            check_money(row, reviewed, archived, 100_000, 5040, Fraction(3, 10_000))
        reviewed.update(settled_cash_usd="90000.01", dividend_receivables_usd="9.99")
        with self.assertRaisesRegex(ValueError, "движение R"):
            check_money(row, reviewed, archived, 100_000, 5040, Fraction(3, 10_000))

    def test_cent_moved_from_pending_sales_to_cash_at_same_nav(self):
        row, reviewed, archived = fixture()
        row.update(settled_cash_usd="90000.01", unsettled_sales_usd="999.99")
        with self.assertRaisesRegex(ValueError, "компонент settled_cash_usd"):
            check_money(row, reviewed, archived, 100_000, 5040, Fraction(3, 10_000))

    def test_alias_is_required_even_with_same_trace(self):
        first, second = "2020-12-31/0/markowitz/base", "2020-12-31/0/markowitz/pair_24"
        rows = [{"key": key, "trace_sha256": "a" * 64} for key in (first, second)]
        bind_keys(rows, {first, second}, "Учет")
        with self.assertRaisesRegex(ValueError, "полный ключ"):
            bind_keys(rows[:1], {first, second}, "Учет")


if __name__ == "__main__":
    unittest.main()
