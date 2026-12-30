import csv
import importlib.util
import sys
import tempfile
import unittest
from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))

from api import timeline
from run import CYCLE, build, run, summarize


class PublishedCases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = ROOT / CYCLE / "shared"
        with (source / "terms.csv").open(newline="", encoding="utf-8") as file:
            cls.terms = {row["issue"]: row for row in csv.DictReader(file) if row["series"] == "GAP"}
        cls.tables = {}
        for name in ("dates", "cutoffs", "otc", "funds"):
            with (source / f"{name}.csv").open(newline="", encoding="utf-8") as file:
                cls.tables[name] = list(csv.DictReader(file))
        cls.outputs = build(ROOT)

    def evidence(self, issue):
        event = self.terms[issue]
        lists = tuple(
            [row for row in self.tables[table] if row["event_id"] == event["event_id"]]
            for table in ("dates", "cutoffs", "otc", "funds")
        )
        return event, lists

    def at(self, issue, day):
        event, (dates, cutoffs, otc, funds) = self.evidence(issue)
        return timeline(event, dates, cutoffs, otc, funds, day)

    def test_import_module_by_file(self):
        spec = importlib.util.spec_from_file_location("r115_open_api", HERE / "api.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        event, sources = self.evidence("TWX-200101")
        self.assertEqual(module.timeline(event, *sources, "2001-01-12")["economic_from"], "2001-01-12")

    def test_interval_partition_conserves_all_gap_cases(self):
        summary = summarize(ROOT, self.outputs)
        self.assertEqual(summary["events"], 13)
        self.assertEqual(summary["gap_start_states"], {
            "REPLACED_AT_GAP_START": 7,
            "CONVERSION_CUTOFF_UNRESOLVED_AT_GAP": 3,
            "VENUE_TRANSITION": 3,
        })
        self.assertEqual(summary["economic_boundary_known"], 10)
        self.assertEqual(summary["regular_inactive_boundary_known"], 6)
        self.assertEqual(summary["regular_inactive_by_gap_start"], 5)
        self.assertEqual(summary["different_event_and_gap_month"], ["COC-B-200208"])
        self.assertEqual(summary["new_primary_closing_trades_proved"], 0)
        self.assertEqual(summary["wide_market_run"], "STOP")
        by_issue = {row["issue"]: row for row in self.outputs["intervals"]}
        self.assertEqual(by_issue["SGP-200911"]["known_replaced_gap_through"], "2009-11-05")
        self.assertEqual(by_issue["COC-B-200208"]["known_replaced_gap_through"], "UNKNOWN")
        self.assertEqual(by_issue["CBE-201211"]["known_replaced_gap_from"], "UNKNOWN")

    def test_same_day_events_admit_only_confirmed_boundaries(self):
        for issue, event_day, known_from in (
            ("AGC-200108", "2001-08-29", "2001-08-30"),
            ("HET-200801", "2008-01-28", "2008-01-29"),
        ):
            with self.subTest(issue=issue):
                self.assertIsNone(self.at(issue, event_day)["economic_from"])
                self.assertIsNone(self.at(issue, event_day)["inactive_from"])
                self.assertEqual(self.at(issue, event_day)["mark_kind"], "UNKNOWN")
                self.assertEqual(self.at(issue, known_from)["economic_from"], known_from)
                self.assertIsNone(self.at(issue, known_from)["inactive_from"])

        for issue, day in (("RATL-200302", "2003-02-21"), ("CMX-200703", "2007-03-22")):
            with self.subTest(issue=issue):
                end = self.at(issue, day)
                self.assertEqual(end["economic_from"], day)
                self.assertEqual(end["inactive_from"], day)

    def test_coc_month_and_cbe_later_regular_session(self):
        for issue, prior_day, boundary in (
            ("COC-B-200208", "2002-08-30", "2002-09-03"),
            ("CBE-201211", "2012-11-30", "2012-12-03"),
        ):
            with self.subTest(issue=issue):
                early = self.at(issue, prior_day)
                latest = self.at(issue, boundary)
                self.assertIsNone(early["economic_from"])
                self.assertIsNone(early["inactive_from"])
                self.assertEqual(latest["economic_from"], boundary)
                self.assertEqual(latest["inactive_from"], boundary)
                self.assertEqual(latest["economic_evidence"], "DATED_CONVERSION_BY_LATER_INACTIVE_SESSION")

        early = self.at("COC-B-200208", "2002-08-30")
        self.assertEqual(early["mark_kind"], "UNKNOWN")
        self.assertIn("confirmed_trade_date", early["mark_evidence"])

    def test_all_known_dates_start_on_their_own_day(self):
        for row in self.outputs["intervals"]:
            for boundary in ("economic_from", "inactive_from"):
                day = row[boundary]
                if day == "UNKNOWN":
                    continue
                before = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
                with self.subTest(issue=row["issue"], boundary=boundary):
                    self.assertIsNone(self.at(row["issue"], before)[boundary])
                    self.assertEqual(self.at(row["issue"], day)[boundary], day)

    def test_otc_evidence_keeps_trade_close_and_quote_distinct(self):
        expected = (
            ("MIR-201012", "2003-07-15", "observed_pre_halt_trade"),
            ("MIR-201012", "2003-07-16", "UNKNOWN"),
            ("WAMUQ-201203", "2008-09-29", "otc_close_secondary_confirmed"),
            ("MTLQQ-201103", "2009-06-02", "otc_end_of_day_quote_corroborated"),
        )
        self.assertEqual(len(self.outputs["otc_transitions"]), len(expected))
        for issue, day, mark in expected:
            with self.subTest(issue=issue, day=day):
                current = self.at(issue, day)
                self.assertEqual(current["mark_kind"], mark)
                self.assertIsNone(current["economic_from"])
        mir = self.at("MIR-201012", "2003-07-15")
        self.assertIsNone(mir["inactive_from"])
        self.assertEqual(mir["inactive_evidence"], "PRE_HALT_TRADE_ON_REPORTED_INACTIVE_DATE")
        self.assertIn("first_otc_close_unverified", self.at("MIR-201012", "2003-07-16")["mark_evidence"])
        self.assertEqual(self.at("WAMUQ-201203", "2008-09-26")["inactive_from"], "2008-09-26")
        self.assertEqual(self.at("MTLQQ-201103", "2009-06-02")["inactive_from"], "2009-06-02")

    def test_fund_returns_use_prior_valuation_and_exact_units(self):
        rows = self.outputs["cbe_fund_changes"]
        self.assertEqual({row["fund"] for row in rows}, {"IVV", "IWB", "IWD", "IWF", "IWR"})
        self.assertEqual(len(rows), 5)
        for row in rows:
            with self.subTest(fund=row["fund"]):
                self.assertEqual(Fraction(row["change_usd_per_share_exact"]), Fraction(-97, 20))
                self.assertEqual(Fraction(row["change_pct_exact"]), Fraction(-9700, 1587))
                self.assertEqual(row["change_pct"], "-6.112161")
        self.assertEqual(self.at("CBE-201211", "2012-11-30")["mark_kind"], "fund_valuation")
        self.assertEqual(self.at("CBE-201211", "2012-11-29")["mark_kind"], "UNKNOWN")

    def test_future_mark_rows_leave_earlier_queries_unchanged(self):
        issues = {row["event_id"]: issue for issue, row in self.terms.items()}
        for mark in self.outputs["marks"]:
            day = mark["as_of"]
            issue = issues[mark["event_id"]]
            event, (dates, cutoffs, otc, funds) = self.evidence(issue)
            otc_prefix = [row for row in otc if row["date"] <= day]
            funds_prefix = [row for row in funds if row["as_of_date"] <= day]
            with self.subTest(issue=issue, day=day):
                self.assertEqual(
                    timeline(event, dates, cutoffs, otc_prefix, funds_prefix, day),
                    timeline(event, dates, cutoffs, otc, funds, day),
                )

    def test_malformed_structure_raises_value_error(self):
        event, (dates, cutoffs, otc, funds) = self.evidence("TWX-200101")
        with self.assertRaises(ValueError):
            timeline(event, dates, cutoffs, otc, funds, "20010112")
        with self.assertRaises(ValueError):
            timeline(event, dates + dates, cutoffs, otc, funds, "2001-01-12")
        with self.assertRaises(ValueError):
            timeline(event, dates, cutoffs, [{"event_id": "foreign"}], funds, "2001-01-12")

    def test_reports_are_byte_reproducible(self):
        with tempfile.TemporaryDirectory() as folder:
            first = Path(folder) / "first"
            second = Path(folder) / "second"
            run(ROOT, first)
            run(ROOT, second)
            self.assertEqual(sorted(path.name for path in first.iterdir()), [
                "cbe_fund_changes.csv", "intervals.csv", "marks.csv", "otc_transitions.csv",
                "section.md", "summary.json",
            ])
            for path in first.iterdir():
                self.assertEqual(path.read_bytes(), (second / path.name).read_bytes())


if __name__ == "__main__":
    unittest.main()
