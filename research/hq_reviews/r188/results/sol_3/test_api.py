"""Авторские проверки фаз, погашений и сравнения знаков R67"""

from copy import deepcopy
from decimal import Decimal as D
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r188.results.sol_3.api import bridge, study


def _row(book, day, cash, pending, rights, equity, *, paid=0, settled=0, price=0):
    cash, pending, rights, equity = map(D, (cash, pending, rights, equity))
    return {
        "book": book, "date": day, "phase": "MODEL",
        "nav_usd": cash + pending + rights + equity,
        "cash_usd": cash, "pending_usd": pending, "rights_usd": rights, "equity_usd": equity,
        "earned_usd": D(0), "paid_net_usd": D(paid), "settled_sales_net_usd": D(settled),
        "price_change_usd": D(price), "fee_usd": D(0),
    }


class BridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.results = study()

    def test_calendar_phases_and_totals(self):
        columns = (
            "nav_change_usd", "available_change_usd", "pending_change_usd", "rights_change_usd",
            "equity_change_usd", "earned_usd", "paid_usd", "fee_effect_usd", "price_effect_usd",
            "settled_sales_net_usd", "opposite_days",
        )
        for pair, segments in self.results.items():
            with self.subTest(pair=pair):
                full, model, plan = (segments[key] for key in ("full", "MODEL", "PLAN_CLOSE_3"))
                self.assertEqual((model["end"], plan["start"]), ("2020-06-11", "2020-06-11"))
                self.assertEqual(tuple(r["transitions"] for r in (full, model, plan)), (252, 112, 140))
                self.assertEqual(plan["start_nav_gap_usd"], model["end_nav_gap_usd"])
                for key in columns:
                    self.assertEqual(D(full[key]), D(model[key]) + D(plan[key]), key)
                for r in (full, model, plan):
                    self.assertEqual(r["dividend_timing"]["earned_sign"], r["dividend_timing"]["paid_sign"])
        bh = self.results["B-H"]["full"]
        self.assertEqual(D(bh["nav_change_usd"]), D("3833.103344"))
        self.assertEqual(D(bh["earned_usd"]), D("-491.845"))
        self.assertEqual(D(bh["paid_usd"]), D("-333.055"))
        self.assertEqual(D(bh["rights_change_usd"]), D("-158.79"))
        self.assertEqual(bh["dividend_timing"]["opposite_days"], 4)
        self.assertEqual([self.results[p]["full"]["opposite_days"] for p in ("B-H", "H-M", "B-M")],
                         [66, 145, 70])

    def test_december_credit_changes_cash_sign_without_a_nav_credit(self):
        r = self.results["B-H"]["full"]
        example = r["pending_example"]
        self.assertEqual(r["pending_aligned_days"], 12)
        self.assertEqual(example["at"]["date"], "2020-12-01")
        self.assertLess(D(example["at"]["cash_usd"]), 0)
        self.assertGreater(D(example["at"]["nav_usd"]), 0)
        credit = example["next_credit"]
        self.assertEqual(credit["date"], "2020-12-04")
        self.assertEqual(D(credit["available_change_usd"]), D("53513.791045"))
        self.assertEqual(D(credit["pending_change_usd"]), -D(credit["settled_sales_net_usd"]))
        self.assertEqual(D(credit["nav_change_usd"]), D("-188.89"))

    def test_open_claims_roll_once_and_nav_tie_is_excluded(self):
        left = [
            _row("B", "2020-06-11", 8, 20, 4, 20),
            _row("B", "2020-06-12", 32, 0, 0, 20, paid=4, settled=20),
            _row("B", "2020-06-15", 32, 0, 0, "19.999999999", price="-0.000000001"),
        ]
        right = [
            _row("H", "2020-06-11", 12, 0, 2, 38),
            _row("H", "2020-06-12", 14, 0, 0, 38, paid=2),
            _row("H", "2020-06-15", 14, 0, 0, 38),
        ]
        saved = deepcopy((left, right))
        tied = bridge(left[:2], right[:2])
        self.assertEqual(tied["opposite_days"], 0)
        self.assertEqual(D(tied["nav_change_usd"]), 0)
        self.assertEqual(D(tied["earned_usd"]), 0)
        self.assertEqual(D(tied["paid_usd"]), 2)
        self.assertEqual(D(tied["rights_change_usd"]), -2)
        self.assertEqual(D(tied["pending_change_usd"]), -20)
        self.assertEqual(D(tied["new_sales_net_usd"]), 0)
        self.assertEqual(D(tied["available_change_usd"]), 22)
        self.assertEqual(tied["dividend_timing"]["one_zero_days"], 1)
        final = bridge(left, right)
        self.assertEqual(final["opposite_days"], 1)
        self.assertEqual(final["nav_change_usd"], "-0.000000001")
        self.assertEqual((left, right), saved)

    def test_incompatible_paths_stop(self):
        left = [_row("B", "2020-06-11", 5, 0, 0, 0), _row("B", "2020-06-12", 5, 0, 0, 0)]
        right = [_row("H", "2020-06-11", 5, 0, 0, 0), _row("H", "2020-06-15", 5, 0, 0, 0)]
        with self.assertRaisesRegex(ValueError, "^STOP"):
            bridge(left, right)
        right[-1]["date"] = left[-1]["date"]
        left[-1]["earned_usd"] = D("0.000000001")
        with self.assertRaisesRegex(ValueError, "^STOP"):
            bridge(left, right)


if __name__ == "__main__":
    unittest.main()
