import csv
import importlib.util
import itertools
import json
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from api import eligible, width
from run import BASE, calculation, write_result
from study import read_history, threshold_row


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
HISTORY = ROOT / BASE / "shared/history.csv"


class EligibilityTest(unittest.TestCase):
    def test_known_prohibitions_dominate_missing_inputs(self):
        examples = (
            (0, None, None, None, "p60"),
            (None, False, None, None, "all"),
            (None, None, 59, None, "p60"),
            (None, None, None, 71, "q72"),
            (None, None, None, 59, "p60"),
        )
        for args in examples:
            with self.subTest(args=args):
                self.assertEqual(eligible(*args), "NO")

    def test_history_floor_from_strict_run_and_exact_threshold(self):
        self.assertEqual(eligible(1, True, 60, None, "p60"), "YES")
        self.assertEqual(eligible(2, True, 72, None, "q72"), "YES")
        self.assertEqual(eligible(3, True, None, 72, "p72"), "UNKNOWN")
        self.assertEqual(eligible(3, True, 71, 72, "p72"), "NO")
        self.assertEqual(eligible(3, True, 71, 72, "q72"), "YES")

    def test_known_selection_and_unknown_inputs(self):
        self.assertEqual(eligible(1, True, None, None, "all"), "YES")
        self.assertEqual(eligible(None, True, 60, 72, "q60"), "UNKNOWN")
        self.assertEqual(eligible(2, None, 60, 72, "p60"), "UNKNOWN")
        self.assertEqual(eligible(1, True, 4, None, "q60"), "UNKNOWN")

    def test_rejects_bad_types_and_conflicting_runs(self):
        examples = (
            (True, True, 60, 60, "p60"),
            (4, True, 60, 60, "p60"),
            (1, 1, 60, 60, "p60"),
            (1, True, -1, 60, "p60"),
            (1, True, 60, 60.0, "q60"),
            (0, False, 73, 72, "all"),
            (1, True, 60, 60, ["p60"]),
        )
        for args in examples:
            with self.subTest(args=args), self.assertRaises(ValueError):
                eligible(*args)


class WidthTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with HISTORY.open(encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            cls.early = list(itertools.islice(reader, 3))
        with HISTORY.open(encoding="utf-8", newline="") as stream:
            cls.dated = [r for r in csv.DictReader(stream) if r["month"] == "1977-01"]

    def test_calendar_unknown_and_observed_zero(self):
        self.assertEqual(width(self.early, "all"), 1122)
        self.assertIsNone(width(self.early, "p60"))
        self.assertEqual(self.dated[-1]["p60"], "0")
        self.assertEqual(width(self.dated[::-1], "p60"), 590)
        self.assertIsNone(width(self.dated, "p72"))

    def test_rejects_missing_venue_duplicate_and_conflicting_dates(self):
        one, two, last = self.dated
        malformed = (
            self.dated[:2], [one, two, dict(last, venue="1")],
            [one, two, dict(last, signal="1976-12-30")],
            [one, two, dict(last, p60="-1")],
            [dict(row, signal="1977-01-03") for row in self.dated],
        )
        for rows in malformed:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                width(rows, "p60")

    def test_no_assumption_on_unavailable_venue_width(self):
        one, two, last = self.dated
        self.assertIsNone(width([one, two, dict(last, p60="")], "p60"))


class AggregateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables, cls.receipt = calculation(ROOT)

    def test_window_controls_and_all_tied_minima(self):
        self.assertEqual([len(x) for x in self.tables], [2400, 20, 72, 128])
        windows = {(r["years"], r["group"]): r for r in self.receipt["windows"]}
        self.assertEqual(windows[25, "all"]["observations"], 968556)
        self.assertEqual(windows[25, "p60"]["minimum_signals"], ("1996-12-31",))
        self.assertEqual(windows[40, "p72"]["minimum_signals"], ("1982-08-31", "1982-10-29"))
        self.assertEqual(windows[50, "p72"]["minimum"], 550)
        self.assertEqual(windows[50, "p72"]["minimum_signals"], ("1979-02-28", "1979-03-30"))

    def test_thresholds_and_streaks(self):
        rows = self.receipt["thresholds"]
        self.assertTrue(all(r["first_below_signal"] is None and r["below_months"] == 0 for r in rows))
        self.assertEqual(
            [r["continuous_full_years"] for r in rows if r["threshold"] == 500 and r["group"] == "common"],
            [25, 35, 40, 44],
        )
        strict60 = next(r for r in rows if (r["years"], r["group"], r["threshold"]) == (50, "p60", 500))
        self.assertEqual((strict60["first_unknown_month"], strict60["first_qualified_month"]), ("1972-01", "1977-01"))
        self.assertEqual((strict60["unknown_months"], strict60["status"]), (60, "UNKNOWN"))

    def test_known_shortage_and_calendar_unknown_are_distinct(self):
        rows = [("1972-01", "1971-12-31", None), ("1972-02", "1972-01-31", 7), ("1972-03", "1972-02-29", 8)]
        result = threshold_row(rows, 50, "p60", 8)
        self.assertEqual(result["first_unknown_month"], "1972-01")
        self.assertEqual(result["first_below_month"], "1972-02")
        self.assertEqual(result["first_below_width"], 7)
        self.assertEqual(result["first_qualified_month"], "1972-03")
        self.assertEqual(result["status"], "BELOW")
        self.assertEqual(result["continuous_full_years"], 0)

    def test_loss_numerators_and_matching_calendars(self):
        losses = {(r["years"], r["venue"], r["base"], r["kept"]): r for r in self.receipt["venue_losses"]}
        total = losses[25, "ALL", "all", "p60"]
        self.assertEqual(total["loss_share"], Fraction(344452, 968556))
        self.assertEqual(sum(losses[25, v, "all", "p60"]["lost_pairs"] for v in ("1", "2", "3")), 344452)
        self.assertEqual(losses[50, "ALL", "all", "p60"]["calendar_base_pairs"], 58412)
        keep = losses[50, "ALL", "p60", "p72"]
        self.assertEqual((keep["matched_months"], keep["base_pairs"], keep["lost_pairs"]), (528, 818347, 80022))
        self.assertEqual((keep["calendar_known_base_months"], keep["calendar_base_pairs"]), (12, 7143))

    def test_physical_prefix_matches_full_table_on_two_dates(self):
        full = read_history(HISTORY)
        for months in (301, 599):
            with self.subTest(months=months), tempfile.TemporaryDirectory() as temp:
                prefix = Path(temp) / "history.csv"
                with HISTORY.open(encoding="utf-8", newline="") as stream, prefix.open("w", encoding="utf-8", newline="") as out:
                    out.writelines(itertools.islice(stream, months * 3 + 1))
                sliced = read_history(prefix)
                self.assertEqual(sliced, full[:months])
        self.assertEqual(full[300]["signal"], "1996-12-31")
        self.assertEqual(full[598]["month"], "2021-11")


class PublicationTest(unittest.TestCase):
    def test_module_import_by_path(self):
        before = sys.path[:]
        spec = importlib.util.spec_from_file_location("r114_sol1_api", HERE / "api.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(sys.path, before)
        self.assertTrue(callable(module.width) and callable(module.eligible))

    def test_statuses_for_missing_or_changed_manifest(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            output = root / "output"
            self.assertEqual(write_result(root, output), "UNKNOWN")
            (root / BASE).mkdir(parents=True)
            (root / BASE / "sol_1.sha256").write_text("bad\n", encoding="utf-8")
            self.assertEqual(write_result(root, output), "STOP")
            summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["scope"]["purchase_feasibility"], "UNKNOWN")
            self.assertFalse((output / "windows.csv").exists())


if __name__ == "__main__":
    unittest.main()
