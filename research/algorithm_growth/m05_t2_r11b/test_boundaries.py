"""Отрицательные проверки связки очереди, количества и денежных дат."""

import unittest
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal

from primary_table import bind_queue
from reconcile_rights import ZERO, eligible_cash, fixed_change, restore

TERMINAL = "2019-05-01"
ISSUE = "synthetic-issue"


def toy_book(due=TERMINAL):
    start = date(2018, 4, 30)
    days = [(start + timedelta(days=offset)).isoformat() for offset in range(252)] + [
        TERMINAL
    ]
    rows = []
    for day in days:
        final = day == TERMINAL
        capital = Decimal("99969.991") if not final else Decimal("99963.9892")
        rights = Decimal(10) if final and due > TERMINAL else ZERO
        if final and due == TERMINAL:
            capital += 10
        equity = Decimal(36 if final else 30)
        rows.append(
            {
                "date": day,
                "nav_usd": str(capital + rights + equity),
                "settled_cash_usd": str(capital),
                "unsettled_sales_usd": "0",
                "dividend_receivables_usd": str(rights),
                "marked_positions_usd": str(equity),
                "position_count": 1,
                "receivable_count": int(bool(rights)),
            }
        )
    trace = {
        "daily_common": rows,
        "stop": None,
        "fills_common": [
            [days[0], ISSUE, "10", "3", "0.009"],
            [TERMINAL, ISSUE, "2", "3", "0.0018"],
        ],
    }
    wire = {
        "dates": days,
        "locked_dividends": [],
        "releases": {},
        "spin_offs": [],
        "split_fractions": [],
        "events": [
            {
                "day": TERMINAL,
                "id": ISSUE,
                "split_ratio": "1",
                "cash_usd": "1",
                "payable_on": due,
                "basis_failure": False,
                "cash_failure": False,
            }
        ],
    }
    return trace, wire


class Boundaries(unittest.TestCase):
    def test_purchase_in_ex_day_does_not_increase_entitlement_and_sale_swap_is_rejected(
        self,
    ):
        trace, wire = toy_book()
        _, positions, claims, _ = restore(trace, wire)
        self.assertEqual(positions[TERMINAL][ISSUE], 10)
        self.assertEqual(claims[TERMINAL, ISSUE]["units_at_entitlement"], "10")
        self.assertEqual(
            claims[TERMINAL, ISSUE]["first_available_open"], "AFTER_TERMINAL"
        )
        altered = deepcopy(trace)
        altered["fills_common"][-1][2] = "-2"
        wire["releases"] = {TERMINAL: "2019-05-02"}
        self.assertEqual(
            altered["daily_common"][-1]["nav_usd"], trace["daily_common"][-1]["nav_usd"]
        )
        with self.assertRaisesRegex(ValueError, "settled_cash_usd"):
            restore(altered, wire)

    def test_same_day_dividend_cannot_fund_earlier_fill(self):
        trace, wire = toy_book()
        qty, price, fee = Decimal(1), Decimal(99945), Decimal("29.9835")
        pre_credit = Decimal("99969.991")
        self.assertFalse(eligible_cash(pre_credit, qty, price, fee))
        self.assertTrue(eligible_cash(pre_credit + 10, qty, price, fee))
        trace["fills_common"][-1][2:] = [str(qty), str(price), str(fee)]
        with self.assertRaisesRegex(ValueError, "до появления расчетных денег"):
            restore(trace, wire)

    def test_currency_reclassification_is_rejected_at_identical_nav(self):
        trace, wire = toy_book("2019-05-03")
        restore(trace, wire)
        row = trace["daily_common"][-1]
        nav_before = row["nav_usd"]
        row["settled_cash_usd"] = str(Decimal(row["settled_cash_usd"]) + Decimal(".01"))
        row["dividend_receivables_usd"] = str(
            Decimal(row["dividend_receivables_usd"]) - Decimal(".01")
        )
        self.assertEqual(row["nav_usd"], nav_before)
        with self.assertRaisesRegex(ValueError, "settled_cash_usd"):
            restore(trace, wire)

    def test_missing_claim_and_postponed_cash_have_different_loss_effects(self):
        unpaid = fixed_change(ZERO, ZERO, ZERO, Decimal("11.50"))
        self.assertEqual(unpaid["delta_nav_usd"], "11.50")
        self.assertEqual(Decimal(unpaid["delta_stress_loss_usd"]), ZERO)
        cash_to_claim = fixed_change(Decimal(370), ZERO, ZERO, Decimal(370))
        self.assertEqual(Decimal(cash_to_claim["delta_nav_usd"]), ZERO)
        self.assertEqual(cash_to_claim["delta_stress_loss_usd"], "370")

    def test_incomplete_queue_or_trace_from_other_key_is_rejected(self):
        table = {str(i): {"trace_sha256": str(i)} for i in range(90)}
        known = ("87", "88", "89")
        queue = [
            {"key": str(i), "trace_sha256": str(i), "status_before_T2": "UNKNOWN"}
            for i in range(87)
        ]
        self.assertEqual(len(bind_queue(table, known, queue)), 87)
        with self.assertRaisesRegex(ValueError, "Пропуск"):
            bind_queue(table, known, queue[:-1])
        queue[0]["trace_sha256"] = queue[1]["trace_sha256"]
        with self.assertRaisesRegex(ValueError, "другого ключа"):
            bind_queue(table, known, queue)


if __name__ == "__main__":
    unittest.main()
