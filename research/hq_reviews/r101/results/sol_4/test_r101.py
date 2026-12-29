import csv
import json
import tempfile
import unittest
from collections import defaultdict
from pathlib import Path

from coverage import (
    CONDITIONAL_CLOSE, FIRST_SIGNAL, YEARS, audit_paths, complete_calendar_years,
    longest_month_span, overlap_bounds, shift_month, signal_groups, threshold_status,
    validate_timeline,
)
from run import R101, run
from supplier import specification
from universe import as_of_universe, example_records, registry_examples


class BoundTests(unittest.TestCase):
    def test_all_integer_endpoints_and_intermediate_values(self):
        for size in range(1, 6):
            by_size = defaultdict(lambda: defaultdict(set))
            subsets = range(1 << size)
            for closes in subsets:
                for bars in subsets:
                    observed = by_size[closes.bit_count(), bars.bit_count()]
                    observed["intersection"].add((closes & bars).bit_count())
                    observed["union"].add((closes | bars).bit_count())
                    observed["close_only"].add((closes & ~bars).bit_count())
                    observed["bars_only"].add((bars & ~closes).bit_count())
            for (closes, bars), observed in by_size.items():
                bounds = overlap_bounds(size, closes, bars)
                for field, counts in observed.items():
                    lo, hi = bounds[f"{field}_lo"], bounds[f"{field}_hi"]
                    self.assertEqual(counts, set(range(lo, hi + 1)))

    def test_unlinked_sets_and_boundary(self):
        bounds = overlap_bounds(500, 496, 279)
        self.assertEqual((bounds["intersection_lo"], bounds["intersection_hi"]), (275, 279))
        self.assertEqual((bounds["close_only_lo"], bounds["close_only_hi"]), (217, 221))
        self.assertEqual((bounds["unlinked_intersection_lo"], bounds["unlinked_intersection_hi"]), (0, 279))
        self.assertEqual((bounds["unlinked_union_lo"], bounds["unlinked_union_hi"]), (496, 775))
        self.assertEqual(bounds["unlinked_close_only_hi"], 496)
        self.assertEqual(threshold_status(475, 500, 475), "GUARANTEED")
        self.assertEqual(threshold_status(440, 475, 475), "POSSIBLE")
        self.assertEqual(threshold_status(440, 474, 475), "BELOW")
        with self.assertRaises(ValueError):
            overlap_bounds(500, 501, 279)


class CalendarAndJoinTests(unittest.TestCase):
    def timeline(self):
        rows = []
        for offset in range(600):
            month = shift_month(FIRST_SIGNAL, offset)
            rows.append({
                "month": month,
                "return_month": shift_month(month, 1),
                **{f"y{years}": str(int(month >= f"{2021-years}-12")) for years in YEARS},
            })
        return rows

    def test_gap_duplicate_and_extra_december(self):
        rows = self.timeline()
        self.assertEqual(validate_timeline(rows)[-1]["return_month"], "2021-12")
        with self.assertRaisesRegex(ValueError, "пропуск"):
            validate_timeline(rows[:16] + rows[17:])
        with self.assertRaisesRegex(ValueError, "дубликат"):
            validate_timeline(rows[:16] + rows[15:16] + rows[17:])
        with self.assertRaises(ValueError):
            validate_timeline([*rows, {"month": "2021-12", "return_month": "2022-01"}])

    def test_contiguous_span_tie_and_calendar_year(self):
        months = ["2001-01", "2001-02", "2000-10", "2000-11", "2001-01"]
        self.assertEqual(longest_month_span(months), {"months": 2, "first": "2000-10", "last": "2000-11"})
        around_year = [shift_month("2001-02", step) for step in range(23)]
        self.assertEqual(complete_calendar_years(around_year), [2002])

    def setUp(self):
        self.release = {"signal_date": "2021-11-30", "signal_at_utc": "2021-11-30T23:00:00Z",
                        "expected_cohort_positions": "2", "original_admitted": "2",
                        "quarantined_admissions": "0"}
        self.signals = [
            {"signal_date": self.release["signal_date"], "security_id": key,
             "price7": "1", "price2": "1", "bars2": "1", "cfo": "0"}
            for key in ("TEST.A", "TEST.B")
        ]
        self.path = {
            "signal_date": self.release["signal_date"], "security_id": "TEST.A",
            "entry": "2021-12-01", "end": "", "quote_status": CONDITIONAL_CLOSE,
            "entry_event_status": "unresolved_cash_amount_or_payment",
            "path_status": "censored_at_development_end",
            "label_quarantine": "0", "unpriced_days": "0.0", "blocked_events": "1.0",
        }

    def test_all_signal_keys_survive_change_or_drop_in_future_path(self):
        signals, releases = list(self.signals), [self.release]
        signal_index, _ = signal_groups(signals, releases)
        baseline = audit_paths(signal_index, [self.path])
        revised = dict(self.path, quote_status="unresolved_price_basis")
        for paths in ([], [revised]):
            comparison = audit_paths(signal_index, paths)
            self.assertEqual([row["security_id"] for row in comparison],
                             [row["security_id"] for row in baseline])
            self.assertEqual([row["following_close_observed"] for row in comparison], [0, 0])
        a, b = baseline
        self.assertEqual(a["actual_execution_status"], "UNKNOWN")
        self.assertIn("UNRESOLVED_CASH_AMOUNT_OR_PAYMENT", a["obstacles"])
        self.assertIsNone(b["quote_status"])
        self.assertIn("S04_ABSENT", b["obstacles"])

    def test_signal_cohort_mismatch_and_duplicate_rejected(self):
        with self.assertRaisesRegex(ValueError, "дубликат"):
            signal_groups([*self.signals, self.signals[0]], [self.release])
        with self.assertRaisesRegex(ValueError, "чистым ядром"):
            signal_groups(self.signals[:1], [self.release])

    def test_unknown_or_duplicate_path_key_and_no_entry_date(self):
        index, _ = signal_groups(self.signals, [self.release])
        with self.assertRaisesRegex(ValueError, "дубликат"):
            audit_paths(index, [self.path, self.path])
        with self.assertRaisesRegex(ValueError, "посторонний"):
            audit_paths(index, [dict(self.path, security_id="TEST.C")])
        with self.assertRaisesRegex(ValueError, "без даты"):
            audit_paths(index, [dict(self.path, entry="")])


class UniverseTests(unittest.TestCase):
    def setUp(self):
        self.versions = example_records()
        examples, survivorship = registry_examples()
        self.output = dict(examples)
        self.survivorship = survivorship

    def by_issue(self, case):
        return {row["security_id"]: row for row in self.output[case]["members"]}

    def test_rename_listing_class_and_same_issuer(self):
        before = self.by_issue("january")
        after = self.by_issue("available_rename_cap_pending")
        self.assertEqual(before["TEST.001"]["ticker"], "ALPHA")
        self.assertEqual(after["TEST.001"]["ticker"], "ALFA")
        self.assertEqual(set(before), set(after))
        self.assertNotIn("TEST.006", before)
        self.assertEqual(self.output["january"]["known_issues"], 3)
        self.assertEqual(self.output["january"]["known_issuers"], 2)

    def test_delayed_end_and_ticker_reuse(self):
        self.assertEqual(self.by_issue("exit_report_pending")["TEST.002"]["ticker"], "REUSE")
        self.assertNotIn("TEST.002", self.by_issue("exit_report_available"))
        self.assertEqual(self.by_issue("ticker_reassigned")["TEST.003"]["ticker"], "REUSE")
        self.assertNotIn("TEST.003", self.by_issue("january"))

    def test_listing_and_cap_publication_equality_with_timezone(self):
        self.assertNotIn("TEST.004", self.by_issue("listing_equal_cutoff"))
        self.assertIn("TEST.004", self.by_issue("listing_available"))
        same_instant = as_of_universe(self.versions, "2020-03-16", "2020-03-16T17:00:00-04:00")
        self.assertEqual(same_instant, self.output["listing_equal_cutoff"])
        self.assertIsNone(self.by_issue("capitalization_equal_cutoff")["TEST.001"]["market_cap_cents"])
        self.assertEqual(self.by_issue("capitalization_available")["TEST.001"]["market_cap_cents"], 16_000_000)
        self.assertIsNone(self.by_issue("capitalization_available")["TEST.005"]["market_cap_cents"])

    def test_future_replacement_deletion_and_row_reversal(self):
        day, cutoff = "2020-01-31", "2020-01-31T22:00:00Z"
        initial = as_of_universe(self.versions, day, cutoff)
        without_future = self.versions[:3] + [self.versions[i] for i in (3, 7, 8)]
        mutated_future = [
            dict(row, security_id=None, market_cap_cents=700_000, valid_to="invalid")
            for row in self.versions[4:7]
        ]
        self.assertEqual(as_of_universe(without_future, day, cutoff), initial)
        self.assertEqual(as_of_universe(without_future + mutated_future, day, cutoff), initial)
        self.assertEqual(as_of_universe(reversed(self.versions), day, cutoff), initial)

    def test_duplicate_missing_end_and_overlap_of_available_versions(self):
        day, cutoff = "2020-01-31", "2020-01-31T22:00:00Z"
        duplicate = dict(self.versions[0], available_at_utc="2020-01-02T13:00:00-05:00")
        with self.assertRaisesRegex(ValueError, "дубликат версии"):
            as_of_universe([self.versions[0], duplicate], day, cutoff)
        with self.assertRaisesRegex(ValueError, "пересечение интервалов"):
            as_of_universe([self.versions[0], dict(self.versions[0], interval_id="ID.other")], day, cutoff)
        missing = dict(self.versions[0])
        del missing["valid_to"]
        with self.assertRaisesRegex(ValueError, "нет поля конца"):
            as_of_universe([missing], day, cutoff)

    def test_survivorship_and_unknown_full_market(self):
        self.assertEqual(self.survivorship["incorrectly_removed"], ["TEST.002"])
        self.assertEqual(self.survivorship["incorrectly_backfilled_if_using_final_list"], ["TEST.003", "TEST.004"])
        self.assertEqual(as_of_universe([], "2020-01-31", "2020-01-31T22:00:00Z")["market_denominator_status"],
                         "UNKNOWN")


class OutputTests(unittest.TestCase):
    def test_supplier_anchors(self):
        document = specification()
        self.assertEqual(document["target_exchanges"], ["NYSE", "AMEX", "NASDAQ"])
        self.assertEqual([row["required_decisions"] for row in document["windows"]], [300, 420, 480, 600])
        self.assertEqual([row["first_training_signal_month"] for row in document["windows"]],
                         ["1991-11", "1981-11", "1976-11", "1966-11"])
        self.assertTrue(all(row["exact_first_warmup_session"] is None for row in document["windows"]))

    def test_pinned_input_result(self):
        root = next(parent for parent in Path(__file__).resolve().parents if (parent / R101).is_dir())
        with tempfile.TemporaryDirectory() as temporary:
            out = Path(temporary) / "result"
            run(root, out)
            self.check_outputs(out)

    def check_outputs(self, out):
        summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["market_run"], "STOP")
        self.assertEqual(summary["actual_execution_status"], "UNKNOWN")
        self.assertEqual(summary["evaluation_only_december_2021"]["signal_rows"], 418)
        windows = summary["windows"]
        self.assertEqual([row["missing_months"] for row in windows], [0, 37, 97, 217])
        self.assertEqual([row["signal_rows"] for row in windows], [63968] * 4)
        self.assertEqual([row["conditional_quotes"] for row in windows], [31253] * 4)
        self.assertEqual(summary["frozen_s03_y25_months_ge200_upper"], 233)
        self.assertEqual(summary["calendar_profiles"]["25"]["dated_s03_keys"]["full_return_years"],
                         list(range(2001, 2022)))
        self.assertEqual(summary["future_diagnostic"]["totals_on_decision_axis"]["quote_with_unresolved_entry_event"],
                         5)
        with (out / "months.csv").open(newline="", encoding="utf-8") as file:
            months = list(csv.DictReader(file))
        self.assertEqual(len(months), 600)
        self.assertEqual(len({row["month"] for row in months if row["early_closes253"]}), 120)
        self.assertEqual(months[0]["evidence"], "NO_SOURCE")
        self.assertEqual(months[0]["conditional_quotes"], "")
        self.assertEqual(months[-1]["month"], "2021-11")
        with (out / "early_bounds.csv").open(newline="", encoding="utf-8") as file:
            bounds = list(csv.DictReader(file))
        self.assertEqual(len(bounds), 360)
        self.assertEqual(sum(row["in_y25"] == "1" for row in bounds), 111)
        self.assertEqual({row["unlinked_union_threshold_95pct"] for row in bounds}, {"UNKNOWN"})
        with (out / "s03_s04_obstacles.csv").open(newline="", encoding="utf-8") as file:
            statuses = list(csv.DictReader(file))
        self.assertEqual(len(statuses), 64386)
        self.assertEqual(len({(row["signal_date"], row["security_id"]) for row in statuses}), len(statuses))
        self.assertEqual({row["actual_execution_status"] for row in statuses}, {"UNKNOWN"})
        self.assertEqual(sum(row["in_decision_axis"] == "0" for row in statuses), 418)


if __name__ == "__main__":
    unittest.main()
