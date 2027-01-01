"""Авторские проверки встречных потоков, прав и выручки к расчету"""

from copy import deepcopy
from decimal import Decimal as D
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r193.results.sol_3.api import attribution, study


def _books():
    d0, d1, d2 = "2017-03-31", "2017-04-03", "2017-04-04"
    left = {
        "nav": {d0: D(100000), d1: D(99999), d2: D("100207.40")},
        "signals": [
            {"signal": d0, "execution": d1, "orders": {"A": (10, D(100))},
             "fills": {"A": (10, D(100), D(1))}},
            {"signal": d1, "execution": d2, "orders": {"A": (-5, D(120))},
             "fills": {"A": (-5, D(120), D("0.60"))}},
        ],
        "end": {"cash": D("99005.40"), "sales": D(600), "rights": D(2), "equity": D(600), "paid": D(7)},
    }
    right = {
        "nav": {d0: D(100000), d1: D(100000), d2: D(100000)},
        "signals": [
            {"signal": d0, "execution": d1, "orders": {"Z": (3, D(80))}, "fills": {}},
            {"signal": d1, "execution": d2, "orders": {}, "fills": {}},
        ],
        "end": dict.fromkeys(("cash", "sales", "rights", "equity", "paid"), D(0)),
    }
    right["end"]["cash"] = D(100000)
    return left, right


class AttributionTests(unittest.TestCase):
    def test_published_gap_concentration_and_remaining_equity(self):
        result = study()
        self.assertEqual(list(result), ["M1", "M3", "M10"])
        h_m1 = result["M1"]
        self.assertEqual(h_m1["status"], "PASS")
        self.assertEqual(D(h_m1["gap_usd"]), D("-51.17722"))
        self.assertEqual(D(h_m1["trade_usd"]), D("-47.44"))
        self.assertEqual(D(h_m1["fee_usd"]), D("-0.04278"))
        self.assertEqual(D(h_m1["paid_usd"]), D("-3.78"))
        self.assertEqual(D(h_m1["pending_sales_usd"]), D("-59.23071"))
        self.assertEqual(D(h_m1["cash_usd"]), D("8.05349"))
        concentration = h_m1["issue_concentration"]
        self.assertEqual(concentration["nonzero_count"], 18)
        self.assertEqual(D(concentration["absolute_sum_usd"]), D("431.23474"))
        self.assertEqual(concentration["minimum_for_90pct"], 9)
        self.assertEqual(D(concentration["previous_covered_usd"]), D("378.68521"))
        self.assertEqual(D(concentration["covered_usd"]), D("393.24823"))
        self.assertEqual(result["M1"]["execution_concentration"]["largest_negative"][0]["execution"], "2018-12-03")

        for control, equity in (("M1", 0), ("M3", "-5179.86"), ("M10", "-13812.96")):
            row = result[control]
            self.assertEqual(D(row["equity_usd"]), D(equity))
            self.assertEqual(D(row["flow_residual_usd"]), 0)
            self.assertEqual(D(row["balance_residual_usd"]), 0)
            self.assertEqual(len(row["execution_rows"]), 25)
            for key in ("buy_usd", "sell_usd", "trade_usd", "fee_usd", "net_usd"):
                self.assertEqual(sum(D(x[key]) for x in row["rows"]), D(row[key]))
                self.assertEqual(sum(D(x[key]) for x in row["execution_rows"]), D(row[key]))

    def test_pending_sale_and_paid_dividend_enter_only_once(self):
        l, r = _books()
        saved = deepcopy((l, r))
        pair = attribution(l, r)
        self.assertEqual(pair["status"], "PASS")
        self.assertEqual(D(pair["trade_usd"]), -400)
        self.assertEqual(D(pair["fee_usd"]), D("1.60"))
        self.assertEqual(D(pair["paid_usd"]), 7)
        self.assertEqual(D(pair["rights_usd"]), 2)
        self.assertEqual(D(pair["cash_usd"]), D("-994.60"))
        self.assertEqual(D(pair["pending_sales_usd"]), 600)
        self.assertEqual(D(pair["gap_usd"]), D("207.40"))
        self.assertEqual(pair["gap_by_flows_usd"], pair["gap_by_balances_usd"])
        self.assertEqual([x["id"] for x in pair["rows"]], ["A"])
        self.assertEqual((l, r), saved)

    def test_cent_mismatch_and_unmatched_fill_stop(self):
        l, r = _books()
        last = next(reversed(l["nav"]))
        l["nav"][last] += D("0.0051")
        with self.assertRaisesRegex(ValueError, "^STOP closing NAV"):
            attribution(l, r)
        l, r = _books()
        l["signals"][0]["orders"] = {}
        with self.assertRaisesRegex(ValueError, "^STOP unmatched fill"):
            attribution(l, r)

    def test_unknown_rights_and_missing_fills_preserve_independent_amounts(self):
        l, r = _books()
        del l["end"]["rights"]
        missing_rights = attribution(l, r)
        self.assertEqual(missing_rights["status"], "UNKNOWN")
        self.assertIsNone(missing_rights["rights_usd"])
        self.assertEqual(D(missing_rights["trade_usd"]), -400)
        self.assertEqual(D(missing_rights["gap_usd"]), D("207.40"))

        l, r = _books()
        del l["signals"][0]["fills"]
        missing_fill = attribution(l, r)
        self.assertEqual(missing_fill["status"], "UNKNOWN")
        self.assertIsNone(missing_fill["trade_usd"])
        self.assertIsNone(missing_fill["rows"])
        self.assertEqual(D(missing_fill["gap_by_balances_usd"]), D("207.40"))


if __name__ == "__main__":
    unittest.main()
