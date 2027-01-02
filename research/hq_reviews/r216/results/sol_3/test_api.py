from fractions import Fraction
import unittest

from api import balances, feed, study


def book(cash, rights, shares, pending=0):
    equity = shares * 100
    return {
        "nav": (cash + rights + equity + pending) * feed.USD,
        "cash": cash * feed.USD,
        "pending": pending * feed.USD,
        "rights": rights * feed.USD,
        "equity": equity * feed.USD,
        "shares": {"TEST": shares} if shares else {},
    }


def snapshot(left, right):
    return {"id": "2020-06-11", "phase": "MODEL", "prices": {"TEST": 100 * feed.USD},
            "books": {"B": left, "M": right, "H": right.copy()}}


def order(c):
    return balances(c)["pairs"]["B-M"]["targets"]["ORDER"]


class BalanceTests(unittest.TestCase):
    def test_internal_zero_and_frozen_pending(self):
        target = order(snapshot(book(0, 0, 1, pending=20), book(90, 60, 0)))
        self.assertEqual((target["gap_usd"], target["pending_usd"], target["rights_usd"]), ("-30", "20", "-60"))
        self.assertEqual(target["rho_bp"], "3000")
        rights = target["rights_valuation"]
        self.assertEqual(rights["zero_gap_shares"], {"low": "1/2", "high": "1/2"})
        self.assertEqual((rights["min_rho_bp"], rights["max_rho_bp"]), ("0", "3000"))
        self.assertTrue(rights["strict_switch_without_prices"])
        self.assertFalse(target["value_preserving_transfer_changes_sign"])
        stress = target["stress_1pct"]
        self.assertEqual(stress["rights_share_for_touch"], {"low": "29/60", "high": "31/60"})
        self.assertEqual(stress["at_face"]["min_shortfall_usd"], "29")
        self.assertEqual(stress["at_face"]["min_shortfall_to_target_usd"], "29")
        self.assertEqual(stress["over_rights"]["min_shortfall_usd"], "0")
        self.assertEqual(stress["closest_change_from_face_for_touch_usd"], "29")

    def test_zero_norm_admits_tie_only_from_rights(self):
        target = order(snapshot(book(30, 0, 1), book(0, 60, 1)))
        self.assertEqual((target["status"], target["rho_bp"], target["norm_usd"]), ("NONE", None, "0"))
        rights = target["rights_valuation"]
        self.assertEqual(rights["feasible_shares"], {"low": "1/2", "high": "1/2"})
        self.assertEqual((rights["min_rho_bp"], rights["max_rho_bp"]), ("0", "0"))
        self.assertFalse(rights["all_shares_reachable"])

    def test_feasible_radius_reaches_price_cap_at_internal_share(self):
        target = order(snapshot(book(0, 100, 1), book(50, 0, 0)))
        self.assertEqual((target["status"], target["rho_bp"]), ("NONE", None))
        rights = target["rights_valuation"]
        self.assertEqual(rights["feasible_shares"], {"low": "0", "high": "1/2"})
        self.assertEqual((rights["min_rho_bp"], rights["max_rho_bp"]), ("5000", "10000"))
        self.assertEqual(rights["max_at_share"], "1/2")

    def test_inconsistent_balance_stops(self):
        c = snapshot(book(0, 0, 1, pending=20), book(90, 60, 0))
        c["books"]["B"]["nav"] += 1
        with self.assertRaisesRegex(ValueError, "^STOP"):
            balances(c)

    def test_archive_minimum_shortfall_and_report_format(self):
        report = study()
        self.assertEqual(set(report), {"cases", "summary", "panel"})
        self.assertEqual(len(report["cases"]), 13)
        self.assertEqual(report["summary"]["tested_targets"], 45)
        final = report["cases"][feed.FINAL]
        bm = final["pairs"]["B-M"]["targets"]
        self.assertEqual(Fraction(bm["ORDER"]["gap_usd"]), Fraction(4088865711, feed.USD))
        self.assertTrue(final["pairs"]["H-M"]["targets"]["ORDER"]["cash_only_changes_sign"])

        c = feed.cases()[-1]
        q = feed.targets(c, "B-M")["YEAR"]
        gap, coeff = feed.linear(c, "B-M", q)
        shortage = (gap - Fraction(1, 100) * sum(map(abs, coeff.values()))) / feed.USD
        target = bm["YEAR"]
        self.assertEqual(Fraction(target["stress_1pct"]["over_rights"]["min_shortfall_usd"]), shortage)
        self.assertTrue(103 < shortage < 104)
        self.assertFalse(target["stress_1pct"]["rights_change_touch_result"])

        panel = report["panel"]
        self.assertEqual(set(panel), {"title", "answer", "note", "columns", "rows"})
        self.assertEqual(len(panel["rows"]), 9)
        self.assertEqual(panel["rows"][0][0], "B-M / ORDER")
        self.assertTrue(2 <= len(panel["columns"]) <= 6)
        self.assertTrue(all(type(cell) is str for row in [panel["columns"], *panel["rows"]] for cell in row))
        self.assertTrue(all(len(row) == len(panel["columns"]) for row in panel["rows"]))
