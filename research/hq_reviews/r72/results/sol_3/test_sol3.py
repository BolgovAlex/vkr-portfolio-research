"""Авторские проверки без портфельного состояния и заявок"""

from copy import deepcopy
from fractions import Fraction
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from adapter import process
from audit import PRICE_FIELDS, qualify
from coverage import Chain, pair_coverage
from examples import fixture
from run import HQ, analyze, read_rows, verify_inputs


ROOT = HERE.parents[4]


class BindingTests(unittest.TestCase):
    def setUp(self):
        self.key, self.event, self.proposal, self.close, self.candidate = fixture()
        self.request = dict(self.key, op="event_map", base_status="UNKNOWN", event=self.event, proposal=self.proposal)

    def test_candidate_keeps_base_unknown_and_input_immutable(self):
        before = deepcopy(self.request)
        expected = dict(status="OK", base_status="UNKNOWN", candidate=True)
        self.assertEqual(process(self.request), expected)
        self.assertEqual(qualify(self.close, self.event, self.proposal, self.candidate, self.key["date"]), expected)
        self.assertEqual(self.request, before)
        self.assertEqual(self.close, fixture()[3])
        self.assertEqual(self.candidate, fixture()[4])

    def test_absence_does_not_change_base_status(self):
        for base in ("OK", "UNKNOWN"):
            data = dict(self.request, base_status=base, event=None, proposal=None)
            self.assertEqual(process(data), dict(status="OK", base_status=base, candidate=False))
        self.assertEqual(process(dict(self.request, event=None))["reason"], "PROPOSAL_WITHOUT_EVENT")

    def test_changed_keys_and_invalid_plan_are_stops(self):
        for field in ("event", "proposal"):
            for key, changed in (("signal", "2020-02-28"), ("date", "2020-03-05"), ("security_id", "SYN.OTHER")):
                with self.subTest(field=field, key=key):
                    result = process(dict(self.request, **{field: dict(self.request[field], **{key: changed})}))
                    self.assertEqual((result["status"], result["reason"]), ("STOP", f"{field.upper()}_KEY_MISMATCH"))
        for planned in ("20200312", "2020-03-05"):
            result = process(dict(self.request, proposal=dict(self.proposal, scheduled=planned)))
            self.assertEqual(result["reason"], "INVALID_PROPOSAL_SCHEDULE")

    def test_only_the_linked_dividend_cash_failure_is_a_candidate(self):
        changed = (dict(self.event, event_type="splits"), dict(self.event, cash_failure="False"))
        for event in changed:
            self.assertEqual(process(dict(self.request, event=event))["reason"], "PROPOSAL_REQUIRES_CASH_FAILURE")
        self.assertEqual(process(dict(self.request, base_status="OK"))["reason"], "PROPOSAL_REQUIRES_UNKNOWN_BASE")
        self.assertEqual(process(dict(self.request, proposal=dict(self.proposal, scenario="NEW")))["reason"],
                         "UNSUPPORTED_PROPOSAL_SCENARIO")

    def test_published_example_rejects_non_string_event_values(self):
        sample = json.loads((HERE / "output/example.json").read_bytes())
        self.assertEqual(process(sample["request"]), sample["response"])
        for field, value in (("basis_failure", True), ("usability", [])):
            with self.subTest(field=field):
                changed = dict(sample["request"], event=dict(sample["request"]["event"], **{field: value}))
                self.assertEqual(process(changed), dict(status="STOP", reason="EVENT_FIELD_NOT_STRING", field=field))

    def test_all_present_nested_csv_values_must_be_strings(self):
        for record, field, value in (("event", "cash_failure", False), ("event", "scheduled_date", None),
                                     ("proposal", "scheduled", None), ("proposal", "scheduled", 20200312),
                                     ("proposal", "source_note", {})):
            with self.subTest(record=record, field=field):
                row = dict(self.request[record], **{field: value})
                self.assertEqual(process(dict(self.request, **{record: row})),
                                 dict(status="STOP", reason=f"{record.upper()}_FIELD_NOT_STRING", field=field))
        self.assertEqual(process(dict(self.request, proposal=None, event=dict(self.event, scheduled_date=""))),
                         dict(status="OK", base_status="UNKNOWN", candidate=False))
        self.assertEqual(process(dict(self.request, proposal=None, event=dict(self.event, scheduled_date=None))),
                         dict(status="STOP", reason="EVENT_FIELD_NOT_STRING", field="scheduled_date"))

    def test_both_quote_and_right_are_required_and_admit_no_overwrite(self):
        cases = (
            (self.close, None, self.candidate, "INCOMPLETE_PRICE_AND_EVENT_PAIR"),
            (self.close, self.proposal, None, "INCOMPLETE_PRICE_AND_EVENT_PAIR"),
            (self.close, self.proposal, dict(self.candidate, date="2020-03-09"), "CONDITIONAL_CLOSE_CONFLICT"),
            (dict(self.close, m0_cents="9500"), self.proposal, self.candidate, "ORDINARY_PRICE_STATUS_CONFLICT"),
            (dict(self.close, phase="execution"), self.proposal, self.candidate, "EXPECTED_DATED_CLOSE"),
        )
        for row, proposal, candidate, reason in cases:
            result = qualify(row, self.event, proposal, candidate, self.key["date"])
            self.assertEqual(result, dict(status="STOP", reason=reason))

    def test_future_close_refused_even_when_pair_keys_match(self):
        result = qualify(self.close, self.event, self.proposal, self.candidate, "2020-03-05")
        self.assertEqual(result, dict(status="STOP", reason="FUTURE_CLOSE"))
        self.assertEqual(qualify(self.close, self.event, self.proposal, self.candidate, "2020-03-06")["base_status"], "UNKNOWN")

    def test_isolated_absolute_import_and_json_roundtrip(self):
        code = """
import importlib.util
import json
from pathlib import Path
import sys
from unittest.mock import patch

path, bytes_json = sys.argv[1:]
where = Path.cwd()
spec = importlib.util.spec_from_file_location('r72_events', path)
module = importlib.util.module_from_spec(spec)
with patch('builtins.open', side_effect=AssertionError('unexpected open')), \
     patch('pathlib.Path.open', side_effect=AssertionError('unexpected Path.open')):
    spec.loader.exec_module(module)
    result = module.process(json.loads(bytes_json))
assert Path.cwd() == where
print(json.dumps(result))
"""
        with TemporaryDirectory() as workdir:
            child = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(HERE / "adapter.py"),
                                    json.dumps(self.request)], cwd=workdir, check=True, capture_output=True, text=True)
        self.assertEqual(json.loads(child.stdout), process(self.request))

    def test_adjacent_candidates_do_not_double_count_shared_interval(self):
        signal, sid = "2020-02-28", "SYN.OTHER"
        dates = (signal, "2020-03-02", "2020-03-03", "2020-03-04")
        a = signal, dates[1], sid
        b = signal, dates[2], sid
        path = Chain(signal, sid, True, dates, (True, False, False, True), (None, a, b, None))
        self.assertEqual(pair_coverage([path], set()), (3, 0, 1, 0))
        self.assertEqual(pair_coverage([path], {a, b}), (3, 3, 1, 1))
        self.assertEqual(pair_coverage([path], {a}), (3, 1, 1, 0))


class ArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        verify_inputs(ROOT)
        cls.report, cls.tables, cls.sample = analyze(ROOT)
        cls.prices = {(r["phase"], r["signal"], r["date"], r["security_id"]): r
                      for r in read_rows(ROOT / HQ / "r72/prices/prices.csv")}

    def test_all_43_unknown_and_their_reasons_survive(self):
        missing = [r for r in self.tables["links"] if r["base_status"] == "UNKNOWN"]
        expected = {(s, d, sid) for (phase, s, d, sid), row in self.prices.items()
                    if phase == "close" and row["status"] == "UNKNOWN"}
        self.assertEqual(len(expected), 43)
        self.assertEqual({(r["signal"], r["date"], r["security_id"]) for r in missing}, expected)
        self.assertTrue(all(r["source_change_bp"] is None and r["strict_price_change_status"] == "UNKNOWN" for r in missing))
        self.assertEqual(sum(r["separate_candidate"] for r in missing), 3)
        self.assertEqual(self.report["ordinary_unknown_daily_breakdown"],
                         dict(EVENT_CASH_FAILURE=13, EVENT_BASIS_FAILURE=1, ABSENT_PRICE_FLAGS=21, UNEXPLAINED_PRICE_GAP=8))
        self.assertEqual((self.report["event_keys"], self.report["event_price_changes_observed"]), (152, 138))

    def test_price_moves_by_phase_and_regime_are_exact(self):
        rows = self.tables["links"]
        self.assertEqual(len(rows), 10_319)
        for row in rows:
            s, sid = row["signal"], row["security_id"]
            start = self.prices[row["first_phase"], s, row["first_date"], sid]
            finish = self.prices["close", s, row["date"], sid]
            if start["status"] == finish["status"] == "OK":
                for field in PRICE_FIELDS:
                    first, last = int(start[field]), int(finish[field])
                    self.assertEqual(row[field.removesuffix("_cents") + "_change_bp"], str(10_000 * (Fraction(last, first) - 1)))
            else:
                self.assertEqual(row["strict_price_change_status"], "UNKNOWN")
            self.assertEqual(row["total_return_status"], "UNKNOWN")
        self.assertEqual(sum(r["first_phase"] == "signal" for r in rows), 490)

    def test_12_windows_and_leave_one_out_for_both_populations(self):
        rows = self.tables["gaps"]
        self.assertEqual(len(rows), 130)
        self.assertEqual(len({r["window"] for r in rows if r["window"] != "ALL_WINDOWS"}), 12)
        for cohort, expected in (("ALL_KNOWN_KEYS", (10_319, 490, 10_263, 475, 10_269, 478)),
                                 ("ACTIVE", (4_032, 192, 4_026, 189, 4_032, 192))):
            pooled = [r for r in rows if r["window"] == "ALL_WINDOWS" and r["cohort"] == cohort]
            strict, full = pooled[:2]
            self.assertEqual((strict["eligible_intervals"], strict["eligible_chains"], strict["covered_intervals"],
                              strict["complete_chains"], full["covered_intervals"], full["complete_chains"]), expected)
            self.assertEqual(len(pooled[2:]), 3)
            self.assertTrue(all(r["covered_intervals"] == full["covered_intervals"] - 2
                                and r["complete_chains"] == full["complete_chains"] - 1 for r in pooled[2:]))
        keys = self.tables["conditional"]
        self.assertEqual([r["date"] for r in keys], ["2020-06-12", "2020-10-08", "2020-12-14"])
        self.assertTrue(all(r["active_on_signal"] and r["potential_full_chain"] and not r["strict_full_chain"] for r in keys))

    def test_prefixes_first_two_signals_and_synthetic_returns(self):
        rows = self.tables["prefix_checks"]
        self.assertEqual([(r["through"], r["price_rows"], r["daily_rows"], r["status"]) for r in rows],
                         [("2019-12-31", 16, 0, "OK"), ("2020-01-02", 48, 16, "OK"),
                          ("2020-01-31", 390, 336, "OK"), ("2020-02-03", 434, 358, "OK")])
        first, second = self.tables["synthetic_returns"]
        self.assertEqual((first["price_change_bp"], first["total_return_bp"], first["total_return_status"]), ("-500", None, "UNKNOWN"))
        self.assertEqual((second["price_change_bp"], second["total_return_bp"], second["scope"]), ("-500", "-300", "SYNTHETIC_ONLY"))


if __name__ == "__main__":
    unittest.main()
