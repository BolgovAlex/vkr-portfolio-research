"""Авторские проверки общего префикса, нулей и денежных тождеств"""

import csv
import importlib.util
import json
import re
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from impact import analyze
from r97_sol3_book import claim_details, inspect_book
from r97_sol3_examples import DATES, FIRST, SECOND, claim, examples, journal
from run import BASE, BOOKS, main


ROOT = Path(__file__).resolve().parents[5]


class ImpactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = {case: (base, changed) for case, base, changed in examples()}

    def test_baseline_book_amounts_and_four_outstanding_rights(self):
        expected = {
            ("2019", "H"): (406_750_000, 252_500_000), ("2019", "B"): (0, 0),
            ("2019", "M"): (406_375_000, 252_250_000), ("2021", "H"): (407_125_000, 252_250_000),
            ("2021", "B"): (0, 0), ("2021", "M"): (406_750_000, 252_000_000),
        }
        total_open = 0
        for key, f in BOOKS.items():
            path = json.loads((ROOT / f).read_bytes())
            book = inspect_book(path)
            a = [day.amounts() for day in book.days.values()]
            self.assertEqual(len(a), 252)
            self.assertEqual((max(r["unavailable"] for r in a), a[-1]["open"]), expected[key])
            total_open += sum(r["amount_micro"] > 0 and r["available_open"] is None
                              for r in claim_details(book).values())
            result = analyze(path, deepcopy(path))
            self.assertEqual(result["status"], "OK")
            self.assertTrue(all(v is None or v == 0 for v in result["totals"].values()))
        self.assertEqual(total_open, 4)

    def test_rollforward_and_release_identity_on_every_isolated_day(self):
        for tag, sides in self.cases.items():
            result = analyze(*sides)
            with self.subTest(case=tag):
                self.assertEqual(result["status"], "OK")
                previous_open = accrued = 0
                for a in result["rows"]:
                    accrued += a["earned_diff_micro"]
                    self.assertEqual(previous_open + a["earned_diff_micro"] - a["paid_diff_micro"],
                                     a["open_diff_micro"])
                    self.assertEqual(accrued, a["cumulative_released_diff_micro"] + a["unavailable_diff_micro"])
                    previous_open = a["open_diff_micro"]

    def test_same_totals_different_rights_composition(self):
        r = analyze(*self.cases["EQUAL_SUM_DIFFERENT_COMPOSITION"])
        t = r["totals"]
        self.assertIsNone(t["first_earned_date"])
        self.assertIsNone(t["first_paid_date"])
        self.assertIsNone(t["first_open_date"])
        self.assertEqual((t["first_earned_composition_date"], t["first_open_composition_date"]),
                         (DATES[0], DATES[0]))
        self.assertEqual(t["first_paid_composition_date"], DATES[2])
        self.assertEqual(t["open_composition_only_days"], 2)
        self.assertEqual(sum(row["amount_diff_micro"] for row in r["claim_rows"]), 0)
        self.assertEqual(sum(row["changed_present"] != row["base_present"] for row in r["claim_rows"]), 2)

    def test_zero_and_absent_right_are_distinct(self):
        r = analyze(*self.cases["ABSENT_RIGHT_AND_KNOWN_ZERO"])
        t = r["totals"]
        self.assertEqual((t["earned_diff_micro"], t["paid_diff_micro"], t["open_diff_micro"]),
                         (-3_000_000, -3_000_000, 0))
        self.assertEqual((t["first_earned_date"], t["first_paid_date"], t["first_open_date"]),
                         (DATES[0], DATES[3], DATES[0]))
        zero = next(row for row in r["claim_rows"] if row["security_id"] == SECOND)
        self.assertTrue(zero["base_present"])
        self.assertFalse(zero["changed_present"])
        self.assertEqual(zero["base_amount_micro"], 0)
        self.assertIsNone(zero["changed_amount_micro"])

    def test_paid_on_last_close_has_no_observed_available_open(self):
        result = analyze(*self.cases["PAID_AT_LAST_CLOSE"])
        t = result["totals"]
        self.assertEqual((t["earned_diff_micro"], t["paid_diff_micro"], t["open_diff_micro"]), (0, 0, 0))
        self.assertEqual((t["cumulative_released_diff_micro"], t["unavailable_diff_micro"]),
                         (-4_000_000, 4_000_000))
        self.assertEqual((t["first_paid_date"], t["first_open_date"], t["first_released_date"]),
                         (DATES[1], DATES[1], DATES[2]))
        a, = result["claim_rows"]
        self.assertEqual(a["base_next_signal"], a["base_pay_close"])
        self.assertEqual(a["base_available_to_next_signal_micro"], 0)
        self.assertEqual(a["base_available_open"], DATES[2])
        self.assertEqual(a["base_first_eligible_signal"], DATES[3])
        self.assertEqual(a["changed_pay_close"], DATES[-1])
        self.assertIsNone(a["changed_available_open"])
        self.assertEqual(a["changed_availability_status"], "NEXT_OPEN_UNOBSERVED")

    def test_expected_lag_across_weekend_and_after_next_signal(self):
        for year, origin, pay, opening, sig, days in (
            ("2019", "2019-01-31", "2019-02-01", "2019-02-04", "2019-02-28", 3),
            ("2021", "2021-01-29", "2021-02-01", "2021-02-02", "2021-02-26", 1),
        ):
            path = json.loads((ROOT / BOOKS[year, "H"]).read_bytes())
            a = claim_details(inspect_book(path))["CUSIP.ZZ0000016", origin]
            self.assertEqual((a["pay_close"], a["available_open"], a["first_eligible_signal"]), (pay, opening, sig))
            self.assertEqual((a["pay_to_open_days"], a["available_to_next_signal_micro"],
                              a["next_to_eligible_signal_days"]), (days, 0, 28))

    def test_open_claim_at_end_preserves_the_right_and_null_dates(self):
        base = journal("H", [claim(FIRST, DATES[0], 200, DATES[1])])
        changed = journal("H", [claim(FIRST, DATES[0], 200, None)])
        r = analyze(base, changed)
        self.assertEqual(r["totals"]["open_diff_micro"], 200)
        self.assertEqual(r["totals"]["paid_diff_micro"], -200)
        a, = r["claim_rows"]
        self.assertIsNone(a["changed_pay_close"])
        self.assertIsNone(a["changed_available_open"])
        self.assertEqual(a["changed_availability_status"], "OPEN_RIGHT_AT_THROUGH")

    def test_empty_common_window_is_unknown(self):
        empty = journal("H", [], ())
        r = analyze(empty, deepcopy(empty))
        self.assertEqual(r["status"], "UNKNOWN")
        self.assertEqual(r["issues"][0]["reason"], "NO_COMMON_CONFIRMED_TRANSITION")

    def test_mismatch_and_unsorted_dates_are_stopped(self):
        base = journal("H", [])
        for changed in (journal("M", []), journal("H", [], DATES[:-1]),
                        journal("H", [], (DATES[0], *DATES[2:]))):
            self.assertEqual(analyze(base, changed)["status"], "STOP")
        changed = deepcopy(base)
        changed["daily"][0], changed["daily"][1] = changed["daily"][1], changed["daily"][0]
        self.assertEqual(analyze(base, changed)["status"], "STOP")

    def test_bad_evidence_does_not_become_zero(self):
        base = journal("H", [claim(FIRST, DATES[0], 7, DATES[1])])
        for stamp, field, value, expected in (
            (0, "earned_micro", 8, "STOP"), (0, "earned_micro", None, "UNKNOWN"),
            (1, "paid_micro", 8, "STOP"), (0, "rights_micro", 8, "STOP"), (0, "rights_micro", True, "STOP"),
        ):
            changed = deepcopy(base)
            changed["daily"][stamp][field] = value
            self.assertEqual(analyze(base, changed)["status"], expected)
        for tag in ("duplicate", "future"):
            changed = deepcopy(base)
            if tag == "duplicate":
                changed["claims"].append(changed["claims"][0].copy())
            else:
                changed["claims"][0]["pay_close"] = "2019-01-09"
            self.assertEqual(analyze(base, changed)["status"], "STOP")

    def test_isolation_for_each_identifier_array_and_synthetic_flag(self):
        base = journal("H", [])
        for array in ("claims", "lots", "orders"):
            for value in ("CUSIP.XX0000001", "CUSIP.ZZ000000١", "CUSIP.ZZ000001"):
                changed = deepcopy(base)
                changed[array].append({"security_id": value, "date": DATES[0]})
                r = analyze(base, changed)
                self.assertEqual(r["status"], "STOP")
                self.assertIn(f"{array}[0].security_id", r["issues"][0]["key"])
        for value in (1, False, None):
            changed = deepcopy(base)
            changed["synthetic"] = value
            self.assertEqual(analyze(base, changed)["issues"][0]["reason"], "SYNTHETIC_REQUIRED")

    def test_analyze_is_pure_and_json_serializable(self):
        base, changed = self.cases["PAID_AT_LAST_CLOSE"]
        copies = deepcopy((base, changed))
        first = analyze(base, changed)
        self.assertEqual((base, changed), copies)
        self.assertEqual(first, analyze(base, changed))
        self.assertEqual(json.loads(json.dumps(first)), first)

    def test_import_as_in_headquarters(self):
        folder = Path(__file__).resolve().parent
        name = "r97_test_headquarters_import"
        spec = importlib.util.spec_from_file_location(name, folder / "impact.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        sys.path.insert(0, str(folder))
        try:
            spec.loader.exec_module(module)
            self.assertEqual(module.analyze(*self.cases["EQUAL_SUM_DIFFERENT_COMPOSITION"])["status"], "OK")
        finally:
            sys.path.pop(0)
            sys.modules.pop(name)

    def test_published_data_reproduces_without_saved_outputs(self):
        with TemporaryDirectory() as name:
            first, second = (Path(name) / d for d in ("first", "second"))
            for out in (first, second):
                self.assertEqual(main(ROOT, out), 0)
            self.assertEqual({f.name for f in first.iterdir()}, {f.name for f in second.iterdir()})
            for f in first.iterdir():
                self.assertEqual(f.read_bytes(), (second / f.name).read_bytes())
            summary = json.loads((first / "summary.json").read_text())
            self.assertEqual((summary["status"], summary["base_commit"]), ("OK", BASE))
            self.assertEqual(summary["scope_status"]["adaptive_comparison"], "UNKNOWN")
            self.assertEqual(len(summary["baseline_identity"]), 6)
            for name, count in (("baseline_days", 1512), ("baseline_claims", 148), ("baseline_books", 6),
                                ("isolated_summary", 3), ("isolated_days", 15), ("isolated_claims", 6)):
                with (first / f"{name}.csv").open(newline="", encoding="utf-8") as file:
                    self.assertEqual(sum(1 for _ in csv.DictReader(file)), count)
            for link in re.findall(r"\[[^]]+\]\(([^)]+)\)", (first / "section.md").read_text()):
                self.assertTrue((first / link).is_file(), link)
