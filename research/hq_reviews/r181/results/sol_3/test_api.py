"""Авторские проверки общего покрытия и правого края"""

from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r181 import feed
from r181.results.sol_3.api import rights, study


class CoverageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = feed.cases()

    def test_group_profiles_use_signal_dates(self):
        r = study()
        self.assertEqual((r["calendar_signals"], r["covered_signals"], r["book_slices"]), (300, 137, 548))
        self.assertEqual((r["outside_signals"], r["flat_in_slices"], r["flat_out_slices"]), (163, 116, 120))
        for group, clear, known, before, after, wrongly_removed in (
            ("HBM", 97, 99, 72, 71, 89), ("HBME", 93, 96, 69, 68, 86),
        ):
            with self.subTest(group=group):
                values = r["groups"][group]
                self.assertEqual([x["count"] for x in values["stages"].values()], [137, 136, known, clear])
                self.assertEqual(values["stages"]["clear_path"]["share"], [clear, 137])
                self.assertEqual([x["count"] for x in values["leave_one_out"].values()], [clear, clear, known])
                self.assertEqual(values["strict_in"]["clear_path"]["count"], before)
                self.assertEqual(values["strict_out"]["clear_path"]["count"], after)
                self.assertEqual(values["first_dependent_clear"]["first"], "2019-06-28")
                self.assertEqual(values["clear_without_pending"]["lost"], wrongly_removed)
                self.assertEqual(values["stages"]["clear_path"]["years"], [2017])
                self.assertEqual(values["stages"]["clear_path"]["longest"], 27)

    def test_censored_session_keeps_visible_pending_and_gap(self):
        tail = self.rows[-1]
        saved = deepcopy(tail)
        for group in feed.GROUPS:
            with self.subTest(group=group):
                self.assertEqual(
                    rights(tail, group),
                    dict(covered=True, observed=False, clear=False, amount_or_term=False,
                         path_gap=True, pending=True),
                )
        self.assertIsNone(tail["after"]["H"]["rights"]["shared_records"])
        self.assertEqual(tail["after"]["H"]["rights"]["close_term_after_window"], 3)
        self.assertEqual(tail, saved)

    def test_no_slice_returns_unknown_fields(self):
        outside = dict(covered=False, observed=None, clear=None, amount_or_term=None,
                       path_gap=None, pending=None)
        self.assertEqual(rights(self.rows[0], "HBM"), outside)
        first = deepcopy(next(row for row in self.rows if row["nominal"]))
        first["after"]["E"]["rights"] = None
        self.assertTrue(rights(first, "HBM")["covered"])
        self.assertEqual(rights(first, "HBME"), outside)

    def test_pending_and_zero_visible_records_do_not_define_clear(self):
        first = next(row for row in self.rows if row["nominal"])
        self.assertTrue(rights(first, "HBME")["pending"])
        self.assertTrue(rights(first, "HBME")["clear"])
        no_records = next(
            row for row in self.rows if rights(row, "HBME")["clear"]
            and any(row["after"][book]["rights"]["without_records_visible"] for book in feed.BOOKS)
        )
        self.assertTrue(rights(no_records, "HBME")["observed"])
        changed = deepcopy(first)
        changed["after"]["H"]["rights"]["slices_with_unresolved_path"] = None
        with self.assertRaises(ValueError):
            rights(changed, "HBME")


if __name__ == "__main__":
    unittest.main()
