from collections import Counter
from fractions import Fraction
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve()
sys.path[:0] = [str(HERE.parents[3]), str(HERE.parent)]

import api
from r186 import feed


class AccountTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = {r["case_id"]: r for r in feed.cases()}
        cls.report = api.study()

    def test_nav_and_cost_have_different_signs_on_largest_gap(self):
        key = "INTC-36000-BUY-100-0-1000"
        r = self.rows[key]
        with patch.object(feed, "cases", side_effect=AssertionError("дополнительное чтение")):
            a = api.account(r)
        self.assertEqual(a["case_id"], key)
        self.assertEqual((a["start_shares"], a["end_shares"]), (0, 100))
        self.assertEqual(Fraction(a["available_usd"]), Fraction("4.0012"))
        self.assertEqual(a["released_reserve_usd"], a["available_usd"])
        self.assertEqual(Fraction(a["nav_change_usd"]), Fraction("-1.3193"))
        self.assertEqual(Fraction(a["total_usd"]), Fraction("-2.6807"))
        self.assertEqual(a["movement_usd"], "-4")
        self.assertEqual(a["gap_bp"], "-80000/5469")
        self.assertEqual(a["residual_usd"], "0")
        self.assertTrue(a["opposite"])
        self.assertEqual(self.report["largest_gap"]["case"], a)
        self.assertEqual(self.report["largest_opposite_gap"]["case"], a)

    def test_reconciles_exact_and_visible_without_merging_denominators(self):
        report = self.report
        self.assertEqual(report["cases_checked"], 2592)
        self.assertEqual(report["status_counts"], {"FULL": 2025, "PARTIAL": 288, "REJECT": 28, "UNKNOWN": 251})
        self.assertEqual(report["residual_usd_max_abs"], "0")
        exact = [r for r in self.rows.values() if r["scope"] == "COMPLETE" and r["q_lo"] > 0]
        reference = Counter(
            (r["side"], r["delay_ms"]) for r in exact if r["nav_change_usd"] * r["total_usd"] > 0
        )
        self.assertEqual(len(exact), 2313)
        self.assertEqual(reference, {("BUY", 1000): 32})
        self.assertEqual(report["exact"]["overall"]["opposite"], 32)
        self.assertEqual(report["exact"]["overall"]["denominator"], 2313)
        self.assertEqual(report["exact"]["by_side_delay_ms"]["BUY"]["1000"]["denominator"], 378)
        self.assertEqual(report["visible_only"]["cases"], 251)
        self.assertIsNone(api._frequency([])["opposite_pct"])

    def test_unknown_uses_visible_size_and_keeps_scope(self):
        b = self.rows["AMZN-36000-BUY-10000-10-1000"]
        a = api.account(b)
        self.assertEqual((a["status"], a["scope"]), ("UNKNOWN", "VISIBLE_ONLY"))
        self.assertEqual((a["q_lo"], a["q_hi"], a["end_shares"]), (1227, 10000, 1227))
        self.assertEqual(Fraction(a["released_reserve_usd"]), Fraction(6_159_837_397, 3125))
        self.assertEqual(a["residual_usd"], "0")
        sell = api.account(self.rows["AMZN-36000-SELL-10000-100-0"])
        self.assertEqual(sell["end_shares"], 8835)
        self.assertGreater(Fraction(sell["pending_usd"]), 0)
        self.assertEqual(sell["available_usd"], "0")
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.account({**b, "scope": "COMPLETE"})

    def test_reject_has_zero_cost_and_no_basis_for_rates(self):
        r = self.rows["AMZN-45000-BUY-100-0-1000"]
        a = api.account(r)
        self.assertEqual((a["q_lo"], a["status"], a["end_shares"]), (0, "REJECT", 0))
        self.assertEqual(a["released_reserve_usd"], str(r["initial_reserved_usd"]))
        self.assertEqual(a["end_nav_usd"], a["start_nav_usd"])
        self.assertEqual(a["total_usd"], "0")
        for key in ("signal_base_usd", "nav_change_bp", "signal_outcome_bp", "gap_bp", "opposite"):
            self.assertIsNone(a[key])

    def test_pending_sale_is_not_spendable_and_premature_credit_stops(self):
        key = "AMZN-43200-SELL-2000-10-0"
        r = self.rows[key]
        a = api.account(r)
        self.assertEqual(a["available_usd"], "0")
        self.assertEqual(Fraction(a["pending_usd"]), Fraction("447285.774"))
        self.assertEqual(a["end_shares"], 0)
        self.assertEqual(self.report["pending_sale_example"]["overstatement_usd"], a["pending_usd"])
        # Подмена выплаты сохраняет NAV, но нарушает доступную кассу
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.account({**r, "final_settled_usd": r["final_unsettled_usd"], "final_unsettled_usd": Fraction(0)})
