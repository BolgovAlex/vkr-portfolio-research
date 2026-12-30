import csv
import importlib.util
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))

from api import FUND_VALUATION, TARGETS, UNKNOWN, availability, make_patches
from run import CYCLE, build, run, summarize


def _rows(name):
    with (ROOT / CYCLE / "shared" / f"{name}.csv").open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


class PublishedCases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t = {row["issue"]: row for row in _rows("conversions")}
        cls.b = {row["issue"]: row for row in _rows("bounds")}
        cls.c = {TARGETS[row["event_id"]]: row for row in _rows("cutoffs")}
        cls.funds = _rows("funds")
        cls.outputs = build(ROOT)

    def inputs(self, issue):
        return self.t[issue], self.b[issue], self.c.get(issue), self.funds if issue == "CBE-201211" else []

    def test_api_import_and_standardized_decisions(self):
        spec = importlib.util.spec_from_file_location("r120_phase_test", HERE / "api.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        patches, _ = module.make_patches(*self.inputs("CBE-201211"))
        self.assertEqual(len(patches), 4)
        for row in patches:
            self.assertEqual(list(row), [
                "case_id", "field", "old", "new", "unit", "status", "evidence_id", "known_at", "scope",
            ])
            self.assertEqual(row["known_at"], UNKNOWN)
            self.assertEqual(row["scope"], "RETROSPECTIVE")

    def test_cbe_fund_marks_are_kept_outside_regular_close(self):
        patches, marks = make_patches(*self.inputs("CBE-201211"))
        fields = {row["field"]: row for row in patches}
        self.assertEqual(fields["gap_price_kind"]["new"], FUND_VALUATION)
        self.assertEqual(fields["gap_price_kind"]["status"], "DOCUMENTED")
        self.assertEqual(fields["gap_close_usd"]["new"], UNKNOWN)
        self.assertEqual(fields["inactive_from"]["new"], "2012-12-03")
        self.assertEqual(fields["inactive_from"]["new"], fields["inactive_from"]["old"])
        self.assertEqual(len(marks), 5)
        self.assertTrue(all(Fraction(row["unit_price"]) == Fraction(149, 2) for row in marks))
        applied = availability(self.t["CBE-201211"], self.b["CBE-201211"], patches, patches, "2012-11-30")
        self.assertEqual(applied["economic_state_at_open"], "PENDING")
        self.assertEqual(applied["gap_price_kind"], FUND_VALUATION)
        self.assertIsNone(applied["gap_close_usd"])
        self.assertIs(applied["regular_close_usable"], False)
        self.assertIsNone(applied["old_available"])
        self.assertEqual(applied["signal_use"], "STOP")

    def test_trade_dates_are_not_created_from_archive_prices_or_suspension_day(self):
        for issue, prior, phase in (
            ("AGC-200108", "2001-08-28", UNKNOWN),
            ("HET-200801", "2008-01-25", "SUSPENSION_DAY_TIME_UNKNOWN"),
        ):
            with self.subTest(issue=issue):
                term, bound, cutoff, funds = self.inputs(issue)
                patches, _ = make_patches(term, bound, cutoff, funds)
                decisions = {row["field"]: row for row in patches}
                self.assertEqual(decisions["last_trade_date"]["old"], prior)
                self.assertEqual(decisions["last_trade_date"]["new"], UNKNOWN)
                self.assertEqual(decisions["inactive_from"]["status"], "UNKNOWN")
                applied = availability(term, bound, patches, patches, term["gap"])
                self.assertEqual(applied["old_regular_market_at_open"], phase)
                self.assertEqual(applied["old_sale_gate"], "STOP_UNCONFIRMED_PHASE")
                self.assertIsNone(applied["old_available"])
                self.assertEqual(applied["prior_positive_price_reference_date"], prior)

    def test_independent_economic_open_only_enables_claim_terms(self):
        for issue, expected_cash, expected_ratio, expected_phase in (
            ("AGC-200108", Fraction(0), Fraction(579, 1000), UNKNOWN),
            ("HET-200801", Fraction(90), Fraction(0), UNKNOWN),
            ("CBE-201211", Fraction(783, 20), Fraction(77479, 100000), "NO_REGULAR_TRADING"),
        ):
            with self.subTest(issue=issue):
                term, bound, cutoff, funds = self.inputs(issue)
                patches, _ = make_patches(term, bound, cutoff, funds)
                applied = availability(term, bound, patches, patches, bound["economic_from"])
                self.assertEqual(applied["economic_state_at_open"], "REPLACED")
                self.assertEqual(applied["old_regular_market_at_open"], expected_phase)
                self.assertEqual(applied["old_available"], 0)
                self.assertEqual(applied["cash_claim_usd_per_old_share"], expected_cash)
                self.assertEqual(applied["successor_claim_per_old_share"], expected_ratio)
                self.assertEqual(applied["free_cash_delta_from_test"], 0)
                self.assertEqual(applied["successor_available_delta_from_test"], 0)
                self.assertIs(applied["execution_allowed"], False)

    def test_old_issue_and_event_day_have_to_match(self):
        term, bound, cutoff, _ = self.inputs("HET-200801")
        for wrong in (
            bound | {"issue": "AGC-200108"}, bound | {"gap_start": "2008-01-29"},
            bound | {"effective": "2008-01-25"}, bound | {"inactive_from": "2008-01-28"},
        ):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                make_patches(term, wrong, cutoff, [])
        assert cutoff is not None
        with self.assertRaises(ValueError):
            make_patches(term, bound, cutoff | {"first_inactive_regular_session": "2008-01-28"}, [])
        with self.assertRaises(ValueError):
            make_patches(term, bound, None, [])

    def test_fund_observation_rejects_foreign_issue_date_and_unit(self):
        term, bound, _, funds = self.inputs("CBE-201211")
        for change in (
            {"event_id": "GAP|HET-200801|2008-01-28|CONVERSION"},
            {"as_of_date": "2012-11-29"}, {"currency": "EUR"}, {"fund": "IWB"},
        ):
            first = next(row for row in funds if row["fund"] == "IVV")
            remaining = [row for row in funds if row["fund"] != "IVV"]
            with self.subTest(change=change), self.assertRaises(ValueError):
                make_patches(term, bound, None, [first | change, *remaining])

    def test_admission_rejects_valuation_as_close_and_scope_substitution(self):
        term, bound, cutoff, funds = self.inputs("CBE-201211")
        patches, _ = make_patches(term, bound, cutoff, funds)
        for change in (
            {"field": "gap_close_usd", "new": "74.50", "status": "DOCUMENTED", "evidence_id": "CBE-FUND-VALUATIONS"},
            {"field": "gap_price_kind", "new": "PRIMARY_REGULAR_CLOSE"},
            {"field": "inactive_from", "new": "2012-11-30"},
            {"field": "gap_price_kind", "scope": "KNOWN_BY_SIGNAL"},
            {"field": "gap_price_kind", "evidence_id": "CBE-BOUNDS"},
        ):
            altered = [row | change if row["field"] == change["field"] else row for row in patches]
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "CONFLICT"):
                availability(term, bound, patches, altered, "2012-11-30")
        with self.assertRaisesRegex(ValueError, "CONFLICT"):
            availability(term, bound, patches, patches + patches[:1], "2012-11-30")

    def test_search_budget_boundaries_and_documented_changes(self):
        summary = summarize(ROOT, self.outputs)
        self.assertEqual(summary["patch_status"], {"DOCUMENTED": 2, "UNKNOWN": 10})
        self.assertEqual(summary["stop_access_routes"], 3)
        self.assertEqual(set(summary["searches_per_case"].values()), {3})
        self.assertEqual(len(summary["documented_changes"]), 1)
        self.assertEqual(summary["documented_changes"][0]["new"], FUND_VALUATION)
        evidence = {row["evidence_id"] for row in self.outputs["sources"]}
        self.assertTrue(all(
            row["evidence_id"] in evidence for row in self.outputs["patches"] if row["status"] == "DOCUMENTED"
        ))

    def test_public_outputs_repeat_byte_for_byte(self):
        with tempfile.TemporaryDirectory() as temp:
            first = Path(temp) / "first"
            second = Path(temp) / "second"
            run(ROOT, first)
            run(ROOT, second)
            self.assertEqual(len(list(first.iterdir())), 8)
            for file in first.iterdir():
                self.assertEqual(file.read_bytes(), (second / file.name).read_bytes())


if __name__ == "__main__":
    unittest.main()
