"""Авторские проверки передачи оценки и границ покрытия R114."""

import csv
from importlib.util import module_from_spec, spec_from_file_location
import inspect
from pathlib import Path
import tempfile
import unittest


ROLE = Path(__file__).resolve().parent
REPO = ROLE.parents[4]


def load(name):
    spec = spec_from_file_location(name, ROLE / f"{name}.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


api = load("api")
run = load("run")


class MarkTests(unittest.TestCase):
    def test_api_and_exact_unit_product(self):
        self.assertEqual(tuple(inspect.signature(api.mark).parameters), ("price", "units", "amount", "same_basis"))
        self.assertEqual(api.mark("positive", 3, 10_000_001, True), {"status": "MARK", "value": 30_000_003})
        self.assertEqual(api.mark("quote", 3, 9_999_999, True), {"status": "QUOTE", "value": 29_999_997})

    def test_empty_and_unknown_are_distinct(self):
        for price in api.PRICE_STATUS:
            with self.subTest(price=price):
                self.assertEqual(api.mark(price, 0, None, None), {"status": "EMPTY", "value": 0})
                self.assertEqual(api.mark(price, 1, None, True), {"status": "UNKNOWN", "value": None})
        self.assertEqual(api.mark("zero", 3, 0, True), {"status": "UNKNOWN", "value": None})

    def test_basis_must_be_confirmed(self):
        for price in ("positive", "quote"):
            for basis in (False, None):
                with self.subTest(price=price, basis=basis):
                    self.assertEqual(api.mark(price, 1, 23_000_000, basis), {"status": "UNKNOWN", "value": None})

    def test_input_conflicts_are_distinct_from_absence(self):
        invalid = (
            ("other", 0, None, None),
            ("positive", -1, 42, True),
            ("positive", False, 42, True),
            ("quote", 1.0, 42, True),
            ("positive", 1, 42, 1),
            ("quote", 1, -42, True),
            ("positive", 1, 42.0, True),
            ("positive", 1, True, True),
            ("positive", 0, 0, None),
            ("quote", 1, 0, True),
            ("zero", 1, 2, True),
            ("absent", 1, 42, False),
            ("blank", 1, 0, None),
        )
        for args in invalid:
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, "STOP"):
                api.mark(*args)

    def test_overlap_bounds_and_first_unavoidable_holding_count(self):
        self.assertEqual(api.overlap_bounds(10, 3, 0), (0, 0))
        self.assertEqual(api.overlap_bounds(10, 0, 10), (0, 0))
        self.assertEqual(api.overlap_bounds(10, 3, 3), (0, 3))
        self.assertEqual(api.overlap_bounds(10, 3, 7), (0, 3))
        self.assertEqual(api.overlap_bounds(10, 3, 8), (1, 3))
        self.assertEqual(api.overlap_bounds(10, 3, 10), (3, 3))
        for args in ((10, 11, 3), (10, 3, 11), (True, 1, 1), (10, -1, 1)):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, "STOP"):
                api.overlap_bounds(*args)


class PublishedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables, cls.summary = run.calculate(REPO)

    def test_main_window_and_prices_at_exit(self):
        expected = {
            "all": (968556, 962031, 293, 6232, 81),
            "p60": (624104, 620675, 45, 3384, 57),
            "q60": (742544, 738152, 171, 4221, 63),
            "p72": (565967, 562995, 32, 2940, 55),
            "q72": (695026, 691058, 149, 3819, 62),
        }
        main = self.summary["windows"]["1997-2021"]
        for group, values in expected.items():
            row = main[group]
            self.assertEqual(tuple(row[f] for f in ("n", "mark", "quote", "unknown", "exit_positive")), values)
            self.assertEqual(row["known_months"], 300)
            self.assertEqual((row["complete_mark"], row["complete_with_quote"]), (0, 0))
            self.assertEqual(row["numeric_values"], 0)
        self.assertEqual((main["all"]["quote_complete_q"], main["all"]["quote_broken_q"]), (292, 1))
        self.assertEqual(self.summary["market_admission"], "STOP")
        self.assertEqual(self.summary["account_nav"], "UNKNOWN")

    def test_dates_and_december_split(self):
        data = self.summary["data"]
        months = self.tables["by_month"]
        self.assertEqual(data, dict(calendar_months=600, outcome_rows=2736, month_group_rows=3000,
                                    group_months_unavailable=264))
        self.assertEqual(len({(row["month"], row["group"]) for row in months}), len(months))
        for row in months:
            if row["status"] == "OK":
                self.assertEqual(row["n"], row["mark"] + row["quote"] + row["unknown"])
                self.assertLessEqual(row["exit_positive"], row["mark"])
            else:
                self.assertIsNone(row["n"])
                self.assertIsNone(row["complete_with_quote"])
        for group in run.GROUPS:
            windows = self.summary["windows"]
            full, first, last = (windows[name][group] for name in ("1997-2021", "first_299", "dec_2021"))
            for name in ("n", "mark", "quote", "unknown", "exit_positive"):
                self.assertEqual(full[name], first[name] + last[name])
        example = self.summary["december_example"]
        self.assertEqual((example["start_pool"], example["unresolved"], example["force_unknown_at"]), (3371, 13, 3359))
        self.assertEqual((example["lower_unresolved"], example["upper_unresolved"]), (0, 8))

    def test_wider_windows_preserve_the_difference_from_quotes(self):
        wins = self.summary["windows"]
        p60_35, p60_40 = wins["1987-2021"]["p60"], wins["1982-2021"]["p60"]
        broad = wins["1982-2021"]["all"]
        self.assertEqual((p60_35["known_months"], p60_35["complete_mark"], p60_35["complete_with_quote"]), (420, 7, 7))
        self.assertEqual((p60_40["known_months"], p60_40["complete_mark"], p60_40["complete_with_quote"]), (480, 20, 23))
        self.assertEqual((broad["known_months"], broad["complete_mark"], broad["complete_with_quote"]), (480, 0, 3))

    def test_gap_counts_reconcile_without_fields_after_end(self):
        source = REPO / run.TASK / "shared"
        grid, calendar = run.read_outcomes(source / "outcomes.csv")
        original = run.read_gaps(source / "gaps.csv", grid, calendar)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "gaps.csv"
            with path.open("w", encoding="utf-8", newline="") as out:
                writer = csv.DictWriter(out, fieldnames=run.GAP_COLUMNS)
                writer.writeheader()
                writer.writerows(row for row, _ in run._rows(source / "gaps.csv", run.GAP_COLUMNS))
            self.assertEqual(run.read_gaps(path, grid, calendar), original)

    def test_missing_gap_multiplicity_is_not_silently_zero(self):
        identity = ("2021-12", "all")
        grid = {identity: dict(positive=8, quote=0, zero=0, blank=0, absent=2)}
        days = {"2021-12": ("2021-11-30", "2021-12-31", 22)}
        row = dict(month="2021-12", signal="2021-11-30", end="2021-12-31", sessions=22,
                   price="absent", q_lag=1, p60="", q60="", p72="", q72="", n=1)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "gaps.csv"
            with path.open("w", encoding="utf-8", newline="") as out:
                writer = csv.DictWriter(out, fieldnames=run.GAP_COLUMNS)
                writer.writeheader()
                writer.writerow(row)
            with self.assertRaisesRegex(ValueError, "STOP не сверены gaps и outcomes"):
                run.read_gaps(path, grid, days)


if __name__ == "__main__":
    unittest.main()
