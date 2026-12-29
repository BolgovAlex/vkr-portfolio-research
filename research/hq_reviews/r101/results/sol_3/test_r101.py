"""Авторские проверки причинности, повторов и переноса учебного состояния"""

import csv
import json
import re
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from r101_coverage import continuity, path_flags
from r101_registry import CASH_OK, COMPLETE, InputIssue, build_registry, candidates_at
from r101_synthetic import examples, step
from run import BASE, WINDOW_HEAD, main


ROOT = Path(__file__).resolve().parents[5]
ID = "CUSIP.ZZ0000001"


def _path(signal, first, last):
    return {"signal_date": signal, "security_id": ID, "entry": first, "end": last,
            "quote_status": "conditional_nominal_vendor_close", "entry_event_status": "no_recorded_event",
            "path_status": COMPLETE, "unpriced_days": "0.0", "blocked_events": "0.0", "label_quarantine": "0"}


def _event(signal, planned, event_date="2020-12-31"):
    return {"signal_date": signal, "security_id": ID, "date": event_date, "event_type": "dividends",
            "event_status": CASH_OK, "payable_on": planned, "cash_failure": "0", "basis_failure": "0"}


class RegistryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.output = Path(temp.name) / "standard"
        if main(ROOT, cls.output) != 0:
            raise AssertionError((cls.output / "summary.json").read_text())
        cls.result = json.loads((cls.output / "summary.json").read_text(encoding="utf-8"))

    def test_exact_key_counts_and_source_scope(self):
        a = self.result["findings"]
        self.assertEqual(self.result["base_commit"], BASE)
        self.assertEqual((a["event_observations"], a["event_candidates"], a["repeat_rows"]), (9224, 8937, 287))
        self.assertEqual((a["metadata_conflicts"], a["repeated_with_term_gaps"]), (0, 23))
        self.assertEqual((a["path_keys_all"], a["paths_outside_decision_axis"]), (31608, 336))
        self.assertEqual((a["term_gap_candidates"], a["paths_touched_by_term_gaps"], a["paths_touched_also_price"]),
                         (1556, 1548, 97))
        self.assertEqual(a["source_complete_with_link_gap"], 5)

    def test_windows_counts_and_proven_horizon_are_separate(self):
        blocks = self.result["windows"]
        self.assertEqual([x["years"] for x in blocks], [25, 35, 40, 50])
        self.assertEqual([x["required"] for x in blocks], [300, 420, 480, 600])
        self.assertEqual([x["months_without_path_source"] for x in blocks], [163, 283, 343, 463])
        for r in blocks:
            self.assertEqual([r[k] for k in ("path_rows", "event_rows", "event_keys", "complete_paths")],
                             [31272, 9224, 8937, 29453])
            self.assertEqual(r["complete_no_known_cause"], 29448)
            self.assertEqual((r["path_longest_months"], r["path_full_return_years"],
                              r["some_complete_full_return_years"], r["all_admitted_complete_months"]),
                             (137, 11, 10, 0))
            self.assertEqual((r["market_status"], r["market_completed_years"], r["new_walk_completed_years"]),
                             ("UNKNOWN", None, 0))

    def test_full_month_axis_and_missing_layer_is_not_zero_cohort(self):
        with (self.output / "months.csv").open(newline="", encoding="utf-8") as file:
            rows = list(csv.DictReader(file))
        self.assertEqual(len(rows), 600)
        self.assertEqual((rows[0]["month"], rows[-1]["month"]), ("1971-12", "2021-11"))
        self.assertEqual((rows[0]["candidate_keys"], rows[0]["path_rows"], rows[0]["cohort_status"]),
                         ("", "0", "NO_COHORT_SOURCE"))
        seen = next(r for r in rows if r["month"] == "2000-01")
        self.assertGreater(int(seen["missing_path_keys"]), 0)
        self.assertEqual(seen["path_rows"], "0")

    def test_repeat_with_equal_fields_preserves_each_link_and_conflict_is_unresolved(self):
        p = [_path("2020-11-30", "2020-12-01", "2021-01-04"),
             _path("2020-12-30", "2020-12-31", "2021-02-01")]
        first = _event("2020-11-30", "2021-01-04")
        second = _event("2020-12-30", "2021-01-04")
        _, candidates, links, _ = build_registry(p, [first, second], {})
        row, = candidates.values()
        self.assertEqual((row["observations"], row["repeat_rows"], len(links)), (2, 1, 2))
        self.assertEqual(row["identity_status"], "REPEAT_IDENTITY_UNVERIFIED")
        self.assertEqual(row["candidate_payable_on"], "2021-01-04")
        second["payable_on"] = "2021-01-05"
        _, candidates, links, _ = build_registry(p, [first, second], {})
        row, = candidates.values()
        self.assertEqual((row["conflict"], row["conflict_fields"], row["candidate_payable_on"]),
                         (1, "payable_on", None))
        self.assertEqual({r["payable_on"] for r in links}, {"2021-01-04", "2021-01-05"})

    def test_duplicate_and_orphan_are_stopped(self):
        p = [_path("2020-11-30", "2020-12-01", "2021-01-04")]
        a = _event("2020-11-30", "2021-01-04")
        with self.assertRaisesRegex(InputIssue, "DUPLICATE_KEY"):
            build_registry(p, [a, a.copy()], {})
        with self.assertRaisesRegex(InputIssue, "NO_PARENT_PATH"):
            build_registry(p, [_event("2020-12-31", "2021-01-04")], {})

    def test_end_equality_and_missing_planned_date_remain_distinct(self):
        p = [_path("2020-11-30", "2020-12-01", "2021-01-04")]
        a = _event("2020-11-30", "2021-01-04")
        _, e, links, _ = build_registry(p, [a], {"2020-11": "2020-12"})
        link, = links
        event, = e.values()
        self.assertEqual((link["after_path_end"], link["after_event_year"], link["after_return_month"]), (0, 1, 1))
        self.assertIsNone(event["actual_payment_at"])
        self.assertIsNone(event["available_at"])
        a["payable_on"] = ""
        _, e, links, _ = build_registry(p, [a], {"2020-11": "2020-12"})
        event, = e.values()
        self.assertEqual(event["basis_status"], "CASH_TERMS_UNKNOWN")
        self.assertIsNone(event["potential_after_event_year"])
        self.assertIsNone(links[0]["after_path_end"])

    def test_no_link_and_missing_path_fields_do_not_establish_completeness(self):
        p = _path("2020-11-30", "2020-12-01", "2021-01-04")
        p["blocked_events"] = ""
        paths, events, _, by_path = build_registry([p], [], {})
        flags, = path_flags(paths, events, by_path).values()
        self.assertTrue(flags["zero_link_rows"])
        self.assertFalse(flags["complete_with_evidence"])
        self.assertEqual(flags["intersection"], "UNKNOWN_FIELDS")

    def test_candidate_causality_at_cutoff_and_under_future_changes(self):
        d = "2020-11-30"
        known = {"signal_date": d, "signal_at_utc": f"{d} 23:00:00+00:00",
                 "original_admitted": "2", "quarantined_admissions": "1"}
        future = {**known, "signal_date": "2020-12-31", "signal_at_utc": "2020-12-31 23:00:00+00:00"}
        one = {"signal_date": d, "security_id": ID}
        later = {**one, "signal_date": "2020-12-31", "security_id": "CUSIP.ZZ0000002"}
        result = candidates_at(d, known["signal_at_utc"], [known, future], [one, later])
        self.assertEqual((result["status"], result["keys"]), ("CONDITIONAL", (ID,)))
        self.assertEqual(result, candidates_at(d, known["signal_at_utc"], [known], [one]))
        future["signal_at_utc"] = "unavailable"
        later["security_id"] = "CUSIP.ZZ0000003"
        self.assertEqual(result, candidates_at(d, known["signal_at_utc"], [known, future], [one, later, later]))
        self.assertEqual(candidates_at(d, "2020-11-30T22:59:59+00:00", [known], [one])["status"], "UNKNOWN")

    def test_contiguous_tie_keeps_first_and_uses_return_year(self):
        source = [
            {"month": "2019-12", "return_month": "2020-01", "ok": 1},
            {"month": "2020-01", "return_month": "2020-02", "ok": 1},
            {"month": "2020-02", "return_month": "2020-03", "ok": 0},
            {"month": "2020-03", "return_month": "2020-04", "ok": 1},
            {"month": "2020-04", "return_month": "2020-05", "ok": 1},
        ]
        stat = continuity(source, lambda row: row["ok"])
        self.assertEqual((stat["months"], stat["longest_months"], stat["first"], stat["last"], stat["full_return_years"]),
                         (4, 2, "2019-12", "2020-01", 0))

    def test_synthetic_sale_split_and_delisting_preserve_nominal(self):
        sale, split, delist = examples()
        self.assertEqual((sale["quantity_after"], split["quantity_after"], delist["quantity_after"]), (0, 12, 8))
        self.assertEqual({r["right_after_micro"] for r in (sale, split, delist)}, {2_000_000})
        self.assertEqual((sale["status"], split["status"], delist["status"]), ("OK", "OK", "UNKNOWN"))
        actual = {"through": "2020-12-01", "positions": {ID: 8}, "claims": [], "synthetic": False}
        before = deepcopy(actual)
        self.assertEqual(step(actual, {"kind": "SELL", "security_id": ID,
                                      "date": "2020-12-02", "synthetic": True, "quantity": 1})["status"], "STOP")
        self.assertEqual(actual, before)

    def test_missing_source_preserves_unknown_calendar_and_windows(self):
        with TemporaryDirectory() as name:
            folder = Path(name)
            out = folder / "out"
            self.assertEqual(main(folder, out), 0)
            packaged = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(packaged["status"], "UNKNOWN")
            with (out / "months.csv").open(newline="", encoding="utf-8") as file:
                months = list(csv.DictReader(file))
            self.assertEqual(len(months), 600)
            self.assertEqual((months[0]["path_rows"], months[0]["cohort_status"]), ("", "UNKNOWN"))
            self.assertEqual([r["market_status"] for r in packaged["windows"]], ["UNKNOWN"] * 4)

    def test_repeat_output_shape_and_links(self):
        with TemporaryDirectory() as name:
            out = Path(name)
            self.assertEqual(main(ROOT, out), 0)
            for original in self.output.iterdir():
                self.assertEqual(original.read_bytes(), (out / original.name).read_bytes())
            with (out / "windows.csv").open(newline="", encoding="utf-8") as file:
                self.assertEqual(tuple(next(csv.reader(file)))[:len(WINDOW_HEAD)], WINDOW_HEAD)
            for link in re.findall(r"\[[^]]+\]\(([^)]+)\)", (out / "section.md").read_text(encoding="utf-8")):
                self.assertTrue((out / link).is_file(), link)
