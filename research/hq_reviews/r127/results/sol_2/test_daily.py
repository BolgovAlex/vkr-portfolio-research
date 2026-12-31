import copy
import importlib.util
import subprocess
import sys
import unittest
from collections import Counter
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

from api import QUOTE, daily
from query import feed, grid, query
from study import anchor_rows, compare_boundary, session_row, strict_time_control


OLD = "2021-01-29"
NEW = "2021-02-26"
ISSUE = "TEST"
DAYS = ["2021-02-01", "2021-02-02", "2021-02-26", "2021-03-01"]


def record(day, kind="path", anchor=OLD, **updates):
    return dict(
        dict(anchor=anchor, security_id=ISSUE, date=day, kind=kind, price=100, quote=QUOTE,
             factor=1, basis_failure=False, event=None, cash_failure=None),
        **updates,
    )


def first_rows():
    return [record(DAYS[0], "entry"), record(DAYS[0])]


class DailyTests(unittest.TestCase):
    def test_exact_key_shape_first_date_and_later_unknowns(self):
        rows = [*first_rows(), record(DAYS[2]), record(DAYS[-1], anchor=NEW, price=200)]
        copy_before = copy.deepcopy(rows)
        result = daily(OLD, ISSUE, DAYS, rows)
        self.assertEqual(list(result), DAYS)
        self.assertEqual(result[DAYS[0]], {"price": 100, "overlap": False, "reason": "OK", "trading": "UNKNOWN"})
        self.assertEqual(result[DAYS[1]]["reason"], "MISSING_PATH")
        self.assertEqual(result[DAYS[2]]["price"], 100)
        self.assertTrue(result[DAYS[-1]]["overlap"])
        self.assertIsNone(result[DAYS[-1]]["price"])
        self.assertEqual(rows, copy_before)

    def test_no_assignment_and_future_paths_do_not_change_first_status(self):
        first = daily(OLD, ISSUE, DAYS[:2], [])
        second = daily(OLD, ISSUE, DAYS, [record(DAYS[2])])
        self.assertEqual(first[DAYS[0]], second[DAYS[0]])
        self.assertEqual(first[DAYS[1]]["reason"], "NO_ROWS_IN_PREFIX")
        self.assertEqual(second[DAYS[2]]["reason"], "NO_ASSIGNMENT")
        self.assertIsNone(second[DAYS[2]]["price"])

    def test_conflict_among_own_rows_only_affects_first_price(self):
        rows = [record(DAYS[0], "entry"), record(DAYS[0], price=100.01), record(DAYS[1])]
        result = daily(OLD, ISSUE, DAYS[:2], rows)
        self.assertEqual(result[DAYS[0]]["reason"], "ENTRY_PATH_CONFLICT")
        self.assertIsNone(result[DAYS[0]]["price"])
        self.assertEqual(result[DAYS[1]]["price"], 100)

    def test_entry_alone_is_not_the_verified_daily_path(self):
        result = daily(OLD, ISSUE, DAYS[:1], [record(DAYS[0], "entry")])
        self.assertEqual(result[DAYS[0]]["reason"], "MISSING_PATH")
        self.assertIsNone(result[DAYS[0]]["price"])

    def test_price_status_and_basis_are_gated(self):
        cases = (
            ({"quote": "unresolved_price_basis", "price": None}, "UNKNOWN_BASIS"),
            ({"basis_failure": True}, "UNKNOWN_BASIS"),
            ({"quote": "invalid_or_missing_archive_bar", "price": None}, "MISSING_ARCHIVE_BAR"),
            ({"quote": "unavailable"}, "UNQUALIFIED_QUOTE"),
            ({"price": 0}, "INVALID_PRICE"),
            ({"price": float("inf")}, "INVALID_PRICE"),
            ({"price": True}, "INVALID_PRICE"),
        )
        for changes, reason in cases:
            with self.subTest(reason=reason):
                item = daily(OLD, ISSUE, DAYS[:2], [*first_rows(), (record(DAYS[1]) | changes)])[DAYS[1]]
                self.assertEqual(item["reason"], reason)
                self.assertIsNone(item["price"])
                self.assertEqual(item["trading"], "UNKNOWN")

    def test_entry_out_of_order_wrong_key_duplicate_and_late_record(self):
        variants = (
            [record(DAYS[1], kind="entry")],
            [record(DAYS[0], security_id="WRONG")],
            [record(DAYS[0]), record(DAYS[0])],
            [record(DAYS[0], anchor=DAYS[0])],
            [record(DAYS[-1])],
        )
        for rows in variants:
            with self.assertRaises(ValueError):
                daily(OLD, ISSUE, DAYS[:2], rows)
        with self.assertRaisesRegex(ValueError, "повторов"):
            daily(OLD, ISSUE, [DAYS[0], DAYS[0]], [])

    def test_import_pure_under_arbitrary_name(self):
        spec = importlib.util.spec_from_file_location("assembly_role", Path(__file__).with_name("api.py"))
        assert spec is not None and spec.loader is not None
        api = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(api)
        with patch.object(Path, "open", side_effect=AssertionError("Доступ к диску из API")):
            self.assertEqual(api.daily(OLD, ISSUE, DAYS, [])[DAYS[0]]["trading"], "UNKNOWN")


def slot(price, *, path=True, assignment=None):
    return {"entry": assignment is not None, "path": path, "assignment_price": assignment,
            "price": price, "reason": "OK" if price is not None else "MISSING_PATH"}


class BoundaryTests(unittest.TestCase):
    def test_cent_comparison_and_relative_measure(self):
        self.assertEqual(compare_boundary(slot(40), slot(40)), ("EQUAL", None))
        self.assertEqual(compare_boundary(slot(40.0), slot(40.01)), ("DIFFERENT", (Fraction(1, 100), Fraction(1, 4000))))
        self.assertEqual(compare_boundary(slot(40), slot(None)), ("NONCOMPARABLE", None))

    def test_overwrite_and_coverage_deduplicate_only_counts(self):
        old = {"E": slot(4), "D": slot(40), "DROP": slot(10), "ADD": slot(None), "OLD": slot(3)}
        new = {"E": slot(4, assignment=4), "D": slot(41), "DROP": slot(None), "ADD": slot(5), "NEW": slot(8)}
        differences = []
        row, cases = session_row(DAYS[-1], old, new, True, Counter(), differences)
        self.assertEqual((row["boundary_two_anchors"], row["boundary_equal"], row["boundary_different"],
                          row["boundary_noncomparable"]), (4, 1, 1, 2))
        self.assertEqual((row["overwrite_removes_known"], row["overwrite_adds_unsupported"]), (1, 1))
        self.assertEqual(row["known_old_without_new_row"], 1)
        self.assertEqual(row["known_new_without_old_row"], 1)
        self.assertEqual(row["daily_issue_days"], 6)
        self.assertEqual(row["daily_anchor_issue_days"], 8)
        self.assertEqual(row["added_issue_days"], 5)
        self.assertEqual(cases, ["D"])

    def test_expected_right_edge_missing_declared_without_forward_fill(self):
        audit = Counter()
        by_day = anchor_rows(OLD, DAYS, {ISSUE: [*first_rows(), record(DAYS[2])]}, {}, audit)
        self.assertEqual(audit["incomplete_dates"], 1)
        self.assertEqual(audit["missing_right_edge"], 1)
        self.assertEqual(by_day[DAYS[-1]][ISSUE]["reason"], "MISSING_PATH")
        self.assertIsNone(by_day[DAYS[-1]][ISSUE]["price"])

    def test_late_time_control_and_unknown_receipt(self):
        self.assertEqual(strict_time_control(), {
            "timely": True, "late_status": False, "late_version": False, "no_received_time": False,
        })


class QueryTests(unittest.TestCase):
    def test_grid_clips_last_window_and_keeps_shared_right_edge(self):
        months = [OLD, NEW, "2021-03-31"]
        sessions = [OLD, *DAYS, months[-1]]
        with (
            patch.object(feed, "FIRST", OLD),
            patch.object(feed, "dates", return_value=months),
            patch.object(feed, "sessions", return_value=sessions),
        ):
            windows = grid()
        self.assertEqual(windows[OLD][1][-1], windows[NEW][1][0])
        self.assertEqual(windows[NEW][1][-1], months[-1])

    def test_query_independent_of_late_values_and_only_allowed_include(self):
        windows = {OLD: (NEW, DAYS), NEW: ("2021-03-31", [DAYS[-1], "2021-03-31"])}
        block = {"day": NEW, "start": OLD, "span": [OLD, *DAYS[:-1]], "nominal": first_rows()}
        later = block | {"nominal": [*first_rows(), {"date": DAYS[1]}]}
        result = []
        for frame in (block, later):
            with (
                patch("query.grid", return_value=windows),
                patch.object(feed, "frames", return_value=iter([frame])) as source,
            ):
                result.append(query(Path("TEST"), OLD, ISSUE, DAYS[0]))
                source.assert_called_once_with(NEW, Path("TEST"), include=("nominal",), first=NEW)
        self.assertEqual(result[0], result[1])
        self.assertEqual(result[0]["coverage"], "CONDITIONAL_ONLY")
        self.assertEqual(result[0]["historical_availability"], "UNKNOWN")

    def test_no_supply_distinguished_from_local_missing_issue(self):
        windows = {OLD: (NEW, DAYS)}
        blank = {"day": NEW, "start": OLD, "span": [OLD, *DAYS[:-1]], "nominal": []}
        other = blank | {"nominal": [record(DAYS[0], "entry", security_id="OTHER")]}
        for frame, expected in ((blank, "NO_S04_SUPPLY"), (other, "LOCAL_GAP")):
            with (
                patch("query.grid", return_value=windows),
                patch.object(feed, "frames", return_value=iter([frame])),
            ):
                result = query(Path("TEST"), OLD, ISSUE, DAYS[0])
            self.assertEqual(result["coverage"], expected)
            self.assertIsNone(result["price"])

    def test_isolated_cli_imports_before_accessing_data(self):
        command = [sys.executable, "-I", "-B", str(Path(__file__).with_name("query.py")), "--help"]
        result = subprocess.run(command, capture_output=True, text=True, check=True)
        self.assertIn("security_id", result.stdout)
