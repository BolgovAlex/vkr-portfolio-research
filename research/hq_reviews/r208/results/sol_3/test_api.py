from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r208 import feed
from r208.results.sol_3.api import ledger, study


def closed_day():
    return {
        "previous": "2020-06-11",
        "date": "2020-06-12",
        "opening": {
            "cash": 100_000_000, "pending": 14_000_000, "rights": 4_000_000,
            "equity": 20_000_000, "nav": 138_000_000,
        },
        "cash": 118_000_000, "pending": 10_996_700, "rights": 3_000_000,
        "equity": 12_000_000, "nav": 143_996_700,
        "cash_change": 18_000_000, "settled_sales_net": 14_000_000, "buy_debit": 0,
        "earned": 3_000_000, "paid_net": 4_000_000, "fee": 3_300,
        "assets": {
            "TEST_A": {
                "h": 2, "l": 1, "q": -1, "p": 11_000_000,
                "fee": 3_300, "earned": 3_000_000, "paid": 4_000_000,
            },
        },
        "accruals": [
            {
                "security_id": "TEST_A", "origin": "2020-06-12",
                "planned": "2020-06-15", "amount_micro": 3_000_000,
            },
        ],
        "payments": [
            {
                "security_id": "TEST_A", "origin": "2020-06-11",
                "planned": "2020-06-12", "amount_micro": 4_000_000,
            },
        ],
    }


class LedgerTests(unittest.TestCase):
    def test_paid_and_settled_only_change_balance_categories(self):
        day = closed_day()
        original = deepcopy(day)
        r = ledger(day)
        self.assertEqual(day, original)
        self.assertEqual(r["status"], "PASS")
        self.assertEqual(r["sale_net"], 10_996_700)
        self.assertEqual(r["settled"], 14_000_000)
        self.assertEqual(r["cash_end"], 118_000_000)
        self.assertEqual(r["pending_end"], 10_996_700)
        self.assertEqual(r["earned"], 3_000_000)
        self.assertEqual(r["paid"], 4_000_000)
        self.assertEqual(r["rights_end"], 3_000_000)
        self.assertEqual(r["nav_change"], 5_996_700)

        for key in ("cash", "cash_change", "nav"):
            day[key] += 4_000_000
        with self.assertRaisesRegex(ValueError, "^STOP"):
            ledger(day)

    def test_zero_event_and_missing_price_have_different_evidence(self):
        day = next(c for c in feed.cases() if c["id"] == "B/2020-01-02")
        r = ledger(day)
        self.assertEqual(r["zero_accruals"], 1)
        self.assertEqual(r["earned"], 0)
        self.assertEqual(r["buy_debit"], 79_436_363_762)
        self.assertEqual(r["nav_change"], -23_823_762)
        without_zero = ledger(dict(day, accruals=[]))
        self.assertEqual(without_zero["earned"], 0)
        self.assertEqual(without_zero["zero_accruals"], 0)
        missing = closed_day()
        missing["assets"]["TEST_A"]["p"] = None
        a = ledger(missing)
        self.assertEqual(a["status"], "UNKNOWN")
        self.assertEqual(a["paid"], 4_000_000)
        self.assertIsNone(a["sale_net"])

    def test_archived_windows_and_two_errors(self):
        r = study()
        self.assertEqual(len(r["cases"]), 756)
        summary = r["summary"]
        self.assertEqual(summary["status"], "PASS")
        bh = summary["pairs"]["B-H"]
        self.assertEqual(bh["MODEL"]["net"], 3_541_761_767)
        self.assertEqual(bh["PLAN_CLOSE_3"]["start_spread"], 3_541_761_767)
        self.assertEqual(bh["PLAN_CLOSE_3"]["net"], 291_341_577)
        total = bh["ALL"]
        self.assertEqual(total["net"], 3_833_103_344)
        self.assertEqual(total["flows"]["earned"], -491_845_000)
        self.assertEqual(total["paid_instead_of_earned"]["error"], 158_790_000)
        self.assertEqual(total["paid_twice"]["error"], -333_055_000)
        for group in summary["pairs"].values():
            for row in group.values():
                for kind in ("paid_instead_of_earned", "paid_twice"):
                    self.assertFalse(row[kind]["change_sign_changed"])
                    self.assertFalse(row[kind]["end_sign_changed"])

    def test_cross_window_and_payment_after_exit(self):
        summary = study()["summary"]
        links = summary["rights_links"]
        self.assertEqual(links["B"]["cross_window"]["payments"], 14)
        self.assertEqual(links["B"]["cross_window"]["zeros"], 13)
        self.assertEqual(links["B"]["cross_window"]["paid"], 3_040_000)
        self.assertEqual(sum(links["H"]["at_path_end"].values()), 158_790_000)
        self.assertEqual(sum(links["M"]["at_path_end"].values()), 164_890_000)
        self.assertEqual(sum(links["B"]["at_path_end"].values()), 0)
        e = links["B"]["after_exit_example"]
        self.assertEqual(e, {
            "key": "CUSIP.478160104/2020-02-24/2020-03-10",
            "exit": "2020-03-02", "paid_on": "2020-03-10", "amount": 23_750_000,
        })
        lot = links["B"]["by_origin"][e["key"]]
        self.assertEqual(lot["earned"], 23_750_000)
        self.assertEqual(lot["payments"], [{"date": "2020-03-10", "amount": 23_750_000}])
        self.assertEqual(lot["balance"], 0)


if __name__ == "__main__":
    unittest.main()
