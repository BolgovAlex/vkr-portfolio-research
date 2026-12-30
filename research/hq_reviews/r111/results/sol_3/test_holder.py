from copy import deepcopy
import importlib.util
from pathlib import Path
import unittest

from holder import (
    CASH_SUPPORTED, SOURCE_CENSORED, SOURCE_COMPLETE, SOURCE_EVENT_INCOMPLETE,
    SOURCE_PRICE_INCOMPLETE, UNRESOLVED_BASIS, classify,
)
from run import analyze, coverage_runs, describe_key

CALENDAR = {"month": "2000-01", "return_month": "2000-02"}


def path(**overrides):
    return {
        "t": "8", "key": "TEST", "entry": "2000-02-01", "end": "2000-03-01",
        "quote_status": "conditional_nominal_vendor_close", "entry_event_status": "no_recorded_event",
        "path_status": SOURCE_COMPLETE, "unpriced_days": "0.0", "blocked_events": "0.0", "label_quarantine": "0",
        **overrides,
    }


def event(**overrides):
    return {
        "t": "8", "key": "TEST", "date": "2000-02-15", "event_type": "dividends",
        "event_status": CASH_SUPPORTED, "payable_on": "2000-03-01",
        "cash_failure": "0", "basis_failure": "0", **overrides,
    }


def unresolved_cash(**overrides):
    return event(**{
        "event_status": "unresolved_cash_amount_or_payment", "payable_on": "", "cash_failure": "1",
        **overrides,
    })


class ClassifyTests(unittest.TestCase):
    def test_absence_of_path_stays_no_layer(self):
        self.assertEqual(classify(None, []), "NO_LAYER")
        self.assertEqual(classify(None, [event()]), "NO_LAYER")

    def test_supported_or_flagged_payment_does_not_replace_path_status(self):
        self.assertEqual(classify(path(), []), "COMPLETE")
        self.assertEqual(classify(path(), [event()]), "COMPLETE")
        self.assertEqual(classify(path(), [unresolved_cash()]), "COMPLETE")
        self.assertEqual(classify(path(path_status=SOURCE_PRICE_INCOMPLETE, unpriced_days="1.0"), [event()]), "INCOMPLETE")

    def test_quarantine_and_holder_event_incomplete(self):
        self.assertEqual(classify(path(label_quarantine="1"), []), "INCOMPLETE")
        self.assertEqual(classify(path(path_status=SOURCE_EVENT_INCOMPLETE, blocked_events="1.0"), []), "INCOMPLETE")

    def test_censoring_retains_precedence(self):
        record = path(path_status=SOURCE_CENSORED, end="", blocked_events="1", label_quarantine="1")
        self.assertEqual(classify(record, [unresolved_cash()]), "CENSORED")

    def test_multiple_kinds_per_key_are_allowed_without_mutation(self):
        record = path(path_status=SOURCE_PRICE_INCOMPLETE, unpriced_days="1", blocked_events="2")
        rows = [unresolved_cash(), event(
            event_type="splits", event_status=UNRESOLVED_BASIS, payable_on="", basis_failure="1",
        )]
        before = deepcopy((record, rows))
        self.assertEqual(classify(record, rows), "INCOMPLETE")
        self.assertEqual((record, rows), before)

    def test_conflicting_keys_are_structural_errors(self):
        for record, rows in (
            (path(), [event(key="OTHER")]),
            (path(), [event(t="9")]),
            (None, [event(), event(key="OTHER")]),
        ):
            with self.subTest(record=record, rows=rows):
                with self.assertRaisesRegex(ValueError, "несовпадающие t или key"):
                    classify(record, rows)

    def test_complete_source_cannot_have_a_blocker(self):
        for fields in ({"blocked_events": "1.0"}, {"unpriced_days": "2"}, {"quote_status": "unresolved_price_basis"}):
            with self.subTest(fields=fields):
                with self.assertRaisesRegex(ValueError, "полный путь содержит"):
                    classify(path(**fields), [])

    def test_bad_path_fields_or_chronology(self):
        cases = [
            path(path_status="unknown_code"), path(end=""), path(path_status=SOURCE_CENSORED),
            path(entry="2000-03-02"), path(entry="2000-02-30"), path(label_quarantine=True),
            path(unpriced_days="0.5"), path(blocked_events="-1"), path(unpriced_days="NaN"),
        ]
        for record in cases:
            with self.subTest(record=record):
                with self.assertRaises(ValueError):
                    classify(record, [])

    def test_bad_event_shape_flags_or_conflicting_status(self):
        missing = event()
        missing.pop("cash_failure")
        for row in (
            missing, event(cash_failure=0), event(basis_failure="2"), event(payable_on=""),
            event(cash_failure="1"), event(payable_on="20000301"),
            unresolved_cash(cash_failure="0"),
            event(event_status=UNRESOLVED_BASIS, payable_on=""),
        ):
            with self.subTest(row=row):
                with self.assertRaises(ValueError):
                    classify(path(), [row])
        with self.assertRaises(ValueError):
            classify(path(), None)

    def test_import_by_full_path(self):
        source = Path(__file__).with_name("holder.py").resolve()
        spec = importlib.util.spec_from_file_location("r111_sol_3_holder", source)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.classify(path(), []), "COMPLETE")


class CoverageTests(unittest.TestCase):
    def test_plan_on_end_is_inside_and_later_plan_filters_a_complete_path(self):
        on_end, rows = describe_key(8, "TEST", "FIRST", CALENDAR, path(), [event()])
        self.assertEqual(rows[0]["timing_status"], "ON_OR_BEFORE_END")
        self.assertEqual(on_end["complete_plan_by_end"], 1)
        later, rows = describe_key(8, "TEST", "FIRST", CALENDAR, path(), [event(payable_on="2000-03-02")])
        self.assertEqual((later["status"], later["complete_no_unresolved"], later["complete_plan_by_end"]),
                         ("COMPLETE", 1, 0))
        self.assertEqual(rows[0]["timing_status"], "AFTER_END")

    def test_unresolved_flag_filters_separately_from_path(self):
        row, events = describe_key(8, "TEST", "LAST", CALENDAR, path(), [unresolved_cash()])
        self.assertEqual(row["status"], "COMPLETE")
        self.assertEqual((row["complete_no_unresolved"], row["complete_plan_by_end"]), (0, 0))
        self.assertEqual(events[0]["timing_status"], "PAYABLE_UNKNOWN")

    def test_timing_without_end_is_unknown(self):
        censored, rows = describe_key(
            8, "TEST", "FIRST|LAST", CALENDAR, path(path_status=SOURCE_CENSORED, end=""), [event()],
        )
        self.assertEqual((censored["status"], censored["reason"]), ("CENSORED", "RIGHT_BOUNDARY"))
        self.assertEqual(rows[0]["timing_status"], "PATH_END_UNKNOWN")

    def test_missing_cash_schedule_is_separate_from_split_schedule(self):
        short = event(event_status="undated_report", payable_on="")
        dividend, _ = describe_key(8, "TEST", "FIRST", CALENDAR, path(), [short])
        split, _ = describe_key(8, "TEST", "FIRST", CALENDAR, path(), [{**short, "event_type": "splits"}])
        self.assertEqual((dividend["complete_no_unresolved"], dividend["complete_plan_by_end"]), (1, 0))
        self.assertEqual(split["complete_plan_by_end"], 1)

    def test_union_counts_shared_key_and_its_multiple_events_once(self):
        members = {
            (8, "FIRST"): {"TEST", "FIRST_ONLY"},
            (8, "LAST"): {"TEST", "LAST_ONLY"},
            (8, "UNION"): {"TEST", "FIRST_ONLY", "LAST_ONLY"},
        }
        paths = {(8, "TEST"): path()}
        event_rows = {(8, "TEST"): [event(), event(date="2000-02-20")]}
        tables = analyze({8: CALENDAR}, members, paths, event_rows)
        per_group = {row["group"]: row for row in tables["coverage"]}
        self.assertEqual(len(tables["holder_keys"]), 3)
        self.assertEqual(len(tables["event_timing"]), 2)
        self.assertEqual(per_group["UNION"]["events"], 2)
        self.assertEqual(per_group["FIRST"]["events"] + per_group["LAST"]["events"], 4)

    def test_run_breaks_on_missing_month_or_failed_gate(self):
        rows = [
            {
                "t": step, "group": "FIRST", "signal_month": f"2000-0{step}",
                "return_month": f"2000-0{step + 1}", "members": 1,
                "complete": full, "complete_no_unresolved": full, "complete_plan_by_end": 0,
            }
            for step, full in [(1, 1), (2, 1), (3, 0), (4, 1), (6, 1)]
        ]
        runs = list(coverage_runs(rows))
        base = [(r["start_t"], r["end_t"]) for r in runs if r["criterion"] == "complete"]
        self.assertEqual(base, [(1, 2), (4, 4), (6, 6)])
        self.assertFalse(any(row["criterion"] == "complete_plan_by_end" for row in runs))


if __name__ == "__main__":
    unittest.main()
