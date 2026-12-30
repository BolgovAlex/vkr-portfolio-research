from fractions import Fraction
from pathlib import Path
from unittest import TestCase

from run import analyze


class PinnedPanelTests(TestCase):
    @classmethod
    def setUpClass(cls):
        shared = Path(__file__).resolve().parents[2] / "shared"
        cls.summary, cls.groups, cls.corrections, cls.seams = analyze(
            shared / "events.csv.gz", shared / "paths.csv.gz"
        )

    def test_distinguishes_event_path_rows_and_economic_events(self):
        self.assertEqual(self.summary["event_path_rows"], 9243)
        self.assertEqual(self.summary["economic_events"], 8956)
        self.assertEqual(self.summary["path_panel"]["shared_issue_sessions"], 30769)
        shared = self.summary["shared_sessions"]
        self.assertEqual((shared["event_path_rows"], shared["economic_events"]), (574, 287))
        self.assertEqual(shared["known_duplication_effect"], 261)
        self.assertEqual(shared["known_duplication_effect_bp"], 259)
        self.assertEqual(self.summary["original_basis_failure_events"], 80)
        self.assertEqual(self.summary["primary_distribution_events"], 1)

    def test_applies_documented_corrections_without_inventing_receipts(self):
        corrections = self.summary["corrections"]
        self.assertEqual((corrections["events"], corrections["restored_both"]), (61, 61))
        self.assertEqual(len({(row["issue"], row["ex_date"]) for row in self.corrections}), 61)
        self.assertEqual(corrections["scheduled_lag_days"]["minimum"], 16)
        self.assertEqual(corrections["scheduled_lag_days"]["median"], 25)
        self.assertEqual(corrections["scheduled_lag_days"]["maximum"], 35)
        self.assertEqual(corrections["calendar_due_crosses_year"], 9)
        self.assertEqual(self.summary["monetary_facts_before"]["MISSING_BOTH"], 1422)
        self.assertEqual(self.summary["monetary_facts_after"]["MISSING_BOTH"], 1361)
        self.assertEqual(self.summary["monetary_facts_after"]["AFTER_WINDOW"], 60)
        self.assertEqual(self.summary["market_execution"], "STOP")
        self.assertTrue(all(row["actual_cash_credit"] == "UNKNOWN" for row in self.corrections))

    def test_actual_overlap_keeps_one_dated_claim(self):
        row, = [row for row in self.seams if (row["issue"], row["ex_date"]) == (103, "2020-12-01")]
        self.assertEqual(row["event_path_rows"], 2)
        self.assertEqual(row["right_usd_one_old_share"], 10)
        self.assertEqual(row["right_usd_one_new_share"], 0)
        self.assertEqual(row["free_delta_usd_from_right"], 0)
        self.assertEqual(row["due"], "2020-12-11")
        self.assertEqual(row["excess_bp_of_reference"], Fraction(2_500_000, 9689))
        self.assertTrue(all(row["actual_cash_credit"] == "UNKNOWN" for row in self.seams))
