from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r203 import feed
from r203.results.sol_3.api import settlement, study


def mixed_sources():
    def day(date, cash, change, pending, rights, debit=0, paid=0, settled=0, earned=0):
        return {
            "date": date, "phase": "MODEL", "cash": cash, "cash_change": change,
            "pending": pending, "rights": rights, "buy_debit": debit,
            "paid_net": paid, "settled_sales_net": settled, "earned": earned,
        }

    return {
        "book": "B", "phase": "MODEL", "signal": "2020-01-02",
        "execution": "2020-01-03", "end": "2020-01-07",
        "reserve": 10_003_000, "slack": 7_000_000,
        "positions": {
            "A": {"held": 1, "target": 0, "sent": -1, "limit": 10_000_000},
            "B": {"held": 0, "target": 10, "sent": 2, "limit": 5_000_000},
        },
        "fills": {
            "A": {"q": -1, "price": 10_000_000, "fee": 3_000},
            "B": {"q": 2, "price": 5_000_000, "fee": 3_000},
        },
        "days": [
            day("2020-01-03", 12_000_000, -5_003_000, 18_997_000, 3_000_000,
                debit=10_003_000, paid=2_000_000, settled=3_000_000, earned=1_000_000),
            day("2020-01-06", 23_000_000, 11_000_000, 8_997_000, 4_000_000,
                paid=1_000_000, settled=10_000_000, earned=2_000_000),
            day("2020-01-07", 34_997_000, 11_997_000, 0, 1_000_000,
                paid=3_000_000, settled=8_997_000),
        ],
    }


class SettlementTests(unittest.TestCase):
    def test_archive_refusal_does_not_create_receivable(self):
        c = next(c for c in feed.cases() if c["id"] == "B/2020-04-30")
        self.assertEqual(c["fills"]["CUSIP.023135106"], {"q": 0, "fee": 0, "price": None})
        self.assertEqual(c["positions"]["CUSIP.023135106"]["sent"], -4)
        # Отсутствие отметок конца не меняет ни одну денежную проводку
        without_marks = dict(c, marks=None)
        result = settlement(without_marks)
        self.assertEqual(result, settlement(c))
        self.assertEqual(result["cash_start"], 22_284_074_166)
        self.assertEqual(result["buy_debit"], 20_755_394_751)
        self.assertEqual(result["sale_net"], 44_639_194_223)
        self.assertEqual(result["settled_sales_net"], 44_639_194_223)
        self.assertEqual(result["purchase_cash"]["after_debit_before_session_credits"], 1_528_679_415)
        self.assertEqual(result["sale_settlement"]["first_date"], "2020-05-06")
        self.assertEqual(result["sale_settlement"]["wait_sessions"], 3)
        self.assertEqual(result["paid_net"], 110_575_000)
        self.assertEqual(result["rights_payments"]["from_opening_rights"], {
            "lo": 110_575_000, "hi": 110_575_000,
        })
        self.assertEqual(result["earned"], 140_760_000)
        self.assertEqual((result["cash_end"], result["pending"], result["rights"]), (
            46_278_448_638, 0, 140_760_000,
        ))
        self.assertEqual(result["target_funding"]["exact_cost"], "57756111637")
        self.assertEqual(result["target_funding"]["at_signal"]["status"], "FAIL")
        self.assertEqual(result["target_funding"]["if_sale_net_available_at_signal"]["status"], "PASS")

    def test_old_pending_and_new_sales_are_not_assigned_one_date(self):
        r = settlement(mixed_sources())
        self.assertEqual(r["pending_start"], 12_000_000)
        self.assertEqual(r["settled_sales_net"], 21_997_000)
        self.assertEqual(r["sale_net"], 9_997_000)
        timing = r["sale_settlement"]
        self.assertEqual(timing["status"], "UNKNOWN")
        self.assertIsNone(timing["first_date"])
        self.assertIsNone(timing["wait_sessions"])
        self.assertEqual(timing["first_possible_date"], "2020-01-03")
        self.assertEqual(timing["received_by_date"], "2020-01-06")
        self.assertEqual(timing["settled_from_current"], {"lo": 9_997_000, "hi": 9_997_000})
        self.assertEqual(r["rights_payments"]["from_opening_rights"], {"lo": 3_000_000, "hi": 4_000_000})
        self.assertEqual(r["rights_payments"]["from_period_accruals"], {"lo": 2_000_000, "hi": 3_000_000})
        self.assertEqual(r["purchase_cash"]["after_debit_before_session_credits"], 7_000_000)
        self.assertEqual(r["cash_end"], 34_997_000)

    def test_archive_totals_and_exact_transition(self):
        result = study()
        summary = result["summary"]["overall"]
        self.assertEqual(summary["decisions"], 36)
        self.assertEqual(summary["sessions"], 756)
        self.assertEqual(summary["buys_covered_at_session_open"], 36)
        self.assertEqual(summary["decisions_with_sales"], 33)
        self.assertEqual(summary["exact_wait_sessions"], {"3": 33})
        self.assertEqual(summary["target_funding_changes"], {"PASS/PASS": 15, "FAIL/PASS": 19, "FAIL/UNKNOWN": 2})
        self.assertEqual(summary["opening_rights_payment_ambiguous"], 21)
        self.assertEqual(result["summary"]["reconciled_transitions"], 33)
        continuation = result["transitions"]["B/2020-05-29"]
        self.assertEqual(continuation, {
            "from_signal": "2020-04-30", "cash": 46_278_448_638,
            "pending": 0, "rights": 140_760_000,
        })
        next_case = result["cases"]["B/2020-05-29"]
        self.assertEqual(next_case["phase"], "PLAN_CLOSE_3")
        self.assertEqual({row["phase"] for row in next_case["days"]}, {"MODEL", "PLAN_CLOSE_3"})

    def test_invalid_cash_stops_and_missing_journal_keeps_executions(self):
        c = mixed_sources()
        missing = settlement(dict(c, days=None))
        self.assertEqual(missing["status"], "UNKNOWN")
        self.assertEqual(missing["buy_debit"], 10_003_000)
        self.assertEqual(missing["sale_net"], 9_997_000)
        self.assertIsNone(missing["cash_end"])
        bad = deepcopy(c)
        bad["days"][1]["cash"] += 1
        with self.assertRaisesRegex(ValueError, "^STOP"):
            settlement(bad)


if __name__ == "__main__":
    unittest.main()
