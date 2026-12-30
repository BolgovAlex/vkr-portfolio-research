from collections import Counter
from fractions import Fraction
from pathlib import Path
from unittest import TestCase

from audit import _book_totals, _delayed_availability, audit
from run import summarize


class PinnedReportTests(TestCase):
    @classmethod
    def setUpClass(cls):
        shared = Path(__file__).resolve().parents[2] / "shared"
        cls.rights, cls.books, cls.corrections, cls.focus = audit(shared)
        cls.summary = summarize(cls.rights, cls.books, cls.corrections, cls.focus)

    def test_book_reconciliation_preserves_exact_microdollars(self):
        r68 = self.summary["r68"]
        self.assertEqual((r68["account_rows"], r68["transitions_checked"]), (759, 756))
        self.assertEqual((r68["unique_earn_events"], r68["earned_book_rows"]), (141, 420))
        self.assertEqual(r68["recorded_paid_book_rows"], 379)
        self.assertEqual(r68["recorded_payments_after_model_due"], 12)
        self.assertEqual(r68["open_keys_at_window_end"], 41)
        self.assertEqual(r68["positive_open_keys_at_window_end"], 6)
        self.assertEqual([book["final_rights_usd"] for book in self.books],
                         [Fraction("158.79"), 0, Fraction("164.89")])
        self.assertEqual(self.books[1]["earned_usd"], Fraction("1417.415"))

    def test_comparisons_and_corrections_keep_absence_separate_from_zero(self):
        counts = Counter(row["accrual_status"] for row in self.rights)
        self.assertEqual(counts, {"MATCH": 106, "ZERO_QUANTITY": 311, "UNKNOWN": 3})
        self.assertEqual(self.summary["r68"]["earliest_nonzero_delta"], "NONE_OBSERVED")
        self.assertEqual(self.summary["r68"]["earliest_comparable_positive"]["origin"], "2020-01-06")
        self.assertEqual(self.summary["r68"]["earliest_positive_without_comparison"]["origin"],
                         "2020-10-08")
        c = self.summary["documented_corrections"]
        self.assertEqual((c["unique_issue_dates"], c["unique_issue_dates_in_r68_calendar"]), (61, 8))
        self.assertEqual(c["queries_with_positive_prior"], 3)
        self.assertEqual(c["queries_missing_both_lot_and_earned_rows"], 21)
        self.assertEqual(c["queries_with_proven_zero_prior"], 0)
        self.assertTrue(all(row["delta_usd"] is None for row in self.corrections
                            if row["exposure"] == "NO_POSITION_OR_RIGHT_ROW"))

    def test_june_mrk_payment_survives_exit_from_issue(self):
        event, = [r for r in self.rights
                  if (r["model"], r["issue"], r["origin"]) == ("B", 249, "2020-06-12")]
        self.assertEqual((event["prior_shares"], event["prior_shares_on_recorded_payment"]),
                         (138, 0))
        self.assertEqual((event["recorded_paid_date"], event["recorded_paid_usd"]),
                         ("2020-07-07", Fraction("84.18")))
        self.assertEqual(event["open_usd_at_window_end"], 0)

    def test_fe_strict_stop_and_conditional_delay_are_distinct(self):
        fe = {r["model"]: r for r in self.focus if r["symbol"] == "FE"}
        self.assertEqual(len(fe), 3)
        self.assertTrue(all(r["strict_transition"] == "STOP" for r in fe.values()))
        self.assertEqual(fe["B"]["observed_right_usd"], 0)
        self.assertEqual(fe["H"]["recorded_post_close"], "2020-03-02")
        self.assertEqual(fe["H"]["baseline_earliest_use"], "2020-03-03")
        self.assertEqual(fe["H"]["delayed_earliest_use"], "2020-03-04")
        self.assertEqual(fe["H"]["cash_delta_at_baseline_earliest_use_usd"], Fraction("-68.25"))
        self.assertEqual(fe["H"]["rights_delta_at_original_close_usd"], Fraction("68.25"))
        self.assertEqual(fe["H"]["nav_delta_at_original_close_usd"], 0)
        self.assertEqual(fe["H"]["actual_spendable"], "UNKNOWN")

    def test_t_terms_are_not_proved_by_an_equal_close_mark(self):
        t = [r for r in self.focus if r["symbol"] == "T"]
        self.assertEqual(len(t), 3)
        self.assertTrue(all(r["source_rate_usd_per_share"] is None and r["source_due"] is None
                            for r in t))
        self.assertTrue(all(r["model_close_usd"] == Fraction("28.61") == r["s04_close_usd"]
                            for r in t))
        self.assertTrue(all(r["rate_implied_by_saved_model_usd_per_share"] == Fraction("0.52")
                            for r in t))
        self.assertTrue(all(r["delayed_earliest_use"] == "2020-11-04" for r in t))

    def test_december_mrk_is_open_and_has_no_spendability_date_in_r68(self):
        dec = [r for r in self.focus if r["symbol"] == "MRK" and r["origin"] == "2020-12-14"]
        self.assertEqual(len(dec), 2)
        self.assertEqual([r["open_usd_at_window_end"] for r in dec],
                         [Fraction("89.05"), Fraction("92.95")])
        self.assertTrue(all(r["source_due"] == "2021-01-08" and r["recorded_post_close"] == ""
                            and r["payment_record_status"] == "DUE_AFTER_R68"
                            and r["delayed_earliest_use"] is None for r in dec))


class LedgerBoundaryTests(TestCase):
    def test_missing_next_session_keeps_cash_effect_unknown(self):
        row = dict(recorded_paid_date="2020-12-30", recorded_paid_usd=Fraction(1, 2))
        result = _delayed_availability(row, ["2020-12-29", "2020-12-30"])
        self.assertIsNone(result["delayed_post_close"])
        self.assertIsNone(result["cash_delta_at_baseline_earliest_use_usd"])

    def test_account_recurrence_detects_removed_claim(self):
        initial, following = "2020-01-02", "2020-01-03"
        entries = {
            ("H", initial): dict(rights_micro="0", earned_micro="", paid_micro=""),
            ("H", following): dict(rights_micro="0", earned_micro="1000000", paid_micro="0"),
        }
        flows = {"earned": Counter({("H", following): 1_000_000}), "paid": Counter()}
        with self.assertRaisesRegex(ValueError, "DAILY_RIGHTS_MISMATCH"):
            _book_totals(entries, {"H": [initial, following]}, flows, [])
