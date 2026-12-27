"""Авторские проверки без обращения к рыночным счетам и старому коду"""

from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from adapter import process
from calendar_audit import Calendar, conditional_rows, opening_check
from examples import AFTER_HORIZON, ORIGIN, event, example, request
from run import R71, analyze, read_rows, verify_inputs


ROOT = HERE.parents[4]


class RightsTests(unittest.TestCase):
    def test_order_zero_amount_and_beyond_calendar_are_preserved(self):
        sample = example()
        p, result = sample["request"], sample["response"]
        expected = [dict(security_id="SYN.CASH", origin=ORIGIN, planned="2020-10-31", amount_micro=17_500_000),
                    dict(security_id="SYN.ZERO", origin=ORIGIN, planned="2020-10-31", amount_micro=0),
                    dict(security_id="SYN.OUTSIDE", origin=ORIGIN, planned=AFTER_HORIZON, amount_micro=7_500_000)]
        self.assertEqual(result, dict(status="OK", claims=expected))
        saved = deepcopy(p)
        for regime in (0, 1, 2):
            scoped = dict(p, regime=regime, scale="19/3")
            self.assertEqual(process(scoped), result)
        self.assertEqual(p, saved)

    def test_unknown_amount_depends_on_position_and_blocks_full_response(self):
        bad = process(request(0, event("SYN.VALID", 1, 5), event("SYN.MISSING", 2, None)))
        self.assertEqual(bad["status"], "UNKNOWN")
        self.assertNotIn("claims", bad)
        self.assertEqual(bad["security_ids"], ["SYN.MISSING"])
        self.assertEqual(process(request(0, event("SYN.MISSING", 0, None))), {"status": "OK", "claims": []})

    def test_duplicate_and_invalid_date_stop_even_with_zero_quantity(self):
        duplicate = process(request(1, event("SYN.X", 0, None), event("SYN.X", 0, 0)))
        self.assertEqual(duplicate["reason"], "DUPLICATE_SECURITY_EVENT")
        self.assertEqual(duplicate["status"], "STOP")
        for invalid in ("2020-09-30", "20201001", "2020-10-32", None):
            with self.subTest(scheduled=invalid):
                result = process(request(1, event("SYN.X", 0, None, invalid)))
                self.assertEqual((result["status"], result["reason"]), ("STOP", "INVALID_SCHEDULED_DATE"))

    def test_integer_contract_excludes_bool_and_preserves_large_values(self):
        for invalid in (True, 1.0, -1, "1"):
            with self.subTest(value=invalid):
                for bad_request in (request(invalid, event("SYN.X", 1, 5)), request(0, event("SYN.X", invalid, 5)),
                                    request(0, event("SYN.X", 1, invalid))):
                    result = process(bad_request)
                    self.assertEqual(result["status"], "STOP")
                    self.assertTrue(result["reason"])
        unit = 10**24 + 4
        result = process(request(1, event("SYN.X", 7, unit)))
        self.assertEqual(json.loads(json.dumps(result))["claims"][0]["amount_micro"], 7 * unit)

    def test_missing_field_remains_contract_error(self):
        incomplete = event("SYN.X", 0, None)
        del incomplete["cash_per_share_micro"]
        self.assertEqual(process(request(0, incomplete))["reason"], "MISSING_EVENT_FIELDS")
        self.assertEqual(process(dict(request(0), date="20201001"))["status"], "STOP")
        self.assertEqual(process(request(2)), dict(status="OK", claims=[]))

    def test_absolute_import_without_working_directory_or_file_reads(self):
        code = """
import importlib.util
import json
from pathlib import Path
import sys
from unittest.mock import patch

path, payload = sys.argv[1:]
where = Path.cwd()
spec = importlib.util.spec_from_file_location('r71_rights', path)
module = importlib.util.module_from_spec(spec)
with patch('builtins.open', side_effect=AssertionError('unexpected open')), \
     patch('pathlib.Path.open', side_effect=AssertionError('unexpected Path.open')):
    spec.loader.exec_module(module)
    response = module.process(json.loads(payload))
assert Path.cwd() == where
print(json.dumps(response))
"""
        sample = example()
        with TemporaryDirectory() as workdir:
            result = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(HERE / "adapter.py"),
                                     json.dumps(sample["request"])], cwd=workdir, check=True, capture_output=True, text=True)
        self.assertEqual(json.loads(result.stdout), sample["response"])


class EvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        verify_inputs(ROOT)
        cls.report, cls.tables, cls.sample = analyze(ROOT)
        base = ROOT / R71
        cls.calendar = Calendar(read_rows(base / "layout/windows.csv"), read_rows(base / "layout/sessions.csv"),
                                read_rows(base / "factors/scale.csv"))

    def test_complete_source_keys_without_promoting_absence(self):
        report, events = self.report, self.tables["events"]
        self.assertEqual((report["marks"], report["sessions"], report["signals"]), (253, 252, 12))
        self.assertEqual(report["coverage_keys"], 10_319)
        self.assertEqual(report["no_source_rows"], 10_167)
        self.assertEqual((report["observed_event_keys"], report["event_source_stop"], report["off_grid_source_rows"]),
                         (152, 14, 0))
        self.assertTrue(all(r["no_source_row_entitlement_status"] == "UNKNOWN" for r in self.tables["coverage"]))
        splits = [r for r in events if r["separate_split_projection"]]
        self.assertEqual([(r["date"], r["security_id"], r["usability"]) for r in splits],
                         [("2020-11-17", "CUSIP.717081103", "STOP")])
        self.assertTrue(all(r["actual_payment"] == "UNKNOWN" for r in events))

    def test_payment_overlaps_and_horizon_are_measured_separately(self):
        r = self.report
        self.assertEqual((r["origins_on_signal"], r["origins_on_next_close"], r["payments_on_origin"]), (20, 6, 0))
        self.assertEqual((r["payments_on_signal"], r["payments_on_next_close"], r["payments_rolled_to_next_session"]),
                         (15, 20, 4))
        self.assertEqual((r["scheduled_outside_horizon"], r["schedule_unknown"], r["schedule_conflicts"],
                          r["event_close_flag_conflicts"]), (13, 14, 0, 0))
        self.assertEqual((r["payments_without_later_open"], r["payments_without_later_funding_signal"]), (1, 20))
        terminal = [row for row in self.tables["events"] if row["model_payment_close"] == self.calendar.days[-1]]
        self.assertEqual([(t["security_id"], t["model_first_open_status"]) for t in terminal],
                         [("CUSIP.375558103", "OUTSIDE_HORIZON")])
        example = self.calendar.payment("2020-10-01", "2020-10-01")
        self.assertTrue(example["payment_on_origin"] and example["payment_on_next_close"])
        self.assertEqual(self.calendar.payment("2020-10-01", "2020-09-30")["plan_calendar_status"], "STOP")

    def test_three_joint_dependencies_and_no_market_admission(self):
        rows = self.tables["conditional"]
        self.assertEqual([(r["date"], r["model_payment_close"], r["date_dependency_status"]) for r in rows],
                         [("2020-06-12", "2020-07-07", "OK"), ("2020-10-08", "2020-11-02", "OK"),
                          ("2020-12-14", None, "OK")])
        self.assertTrue(all(r["no_execution_key"] and r["event_bound"] and r["price_bound"] for r in rows))
        self.assertTrue(all(r["event_source_status"] == "STOP" and r["price_source_status"] == "UNKNOWN"
                            and r["account_admission"] == "NOT_GRANTED" for r in rows))
        self.assertEqual(rows[1]["model_first_possible_signal"], "2020-11-30")

    def test_missing_and_conflicting_synthetic_companions(self):
        proposals, events, closes = [], {}, {}
        for day in ("2020-01-03", "2020-01-06", "2020-01-07"):
            signal, sid = self.calendar.owner[day], "SYN.KEY"
            proposals.append(dict(signal=signal, date=day, security_id=sid, scheduled=day, scenario="PLAN_CLOSE_3"))
            events[signal, day, sid] = dict(usability="STOP", event_type="dividends", cash_failure="True",
                                           basis_failure="False", scheduled_date="")
            closes[signal, day, sid] = dict(admissible="UNKNOWN", cash_failure="true", basis_failure="false")
        first, second, third = events.keys()
        del events[first]
        closes[second]["basis_failure"] = "true"
        rows = conditional_rows(self.calendar, proposals, events, closes, {})
        self.assertEqual([r["date_dependency_status"] for r in rows], ["UNKNOWN", "STOP", "OK"])
        self.assertEqual(conditional_rows(self.calendar, proposals, events, closes, {third: {}})[2]["date_dependency_status"],
                         "STOP")

    def test_exchange_proxy_and_final_settlement_dates(self):
        rows = self.tables["settlements"]
        diffs = [(r["sale_date"], r["exchange_second_session"], r["source_settlement_t_plus_2"])
                 for r in rows if r["substitution_status"] == "STOP"]
        self.assertEqual(diffs, [("2020-10-08", "2020-10-12", "2020-10-13"), ("2020-10-09", "2020-10-13", "2020-10-14"),
                                 ("2020-11-09", "2020-11-11", "2020-11-12"), ("2020-11-10", "2020-11-12", "2020-11-13")])
        self.assertEqual([r["strictly_after_calendar_status"] for r in rows[-3:]], ["OUTSIDE_HORIZON"] * 3)
        self.assertEqual([r["source_settlement_t_plus_2"] for r in rows[-3:]], ["2020-12-30", "UNKNOWN", "UNKNOWN"])
        self.assertTrue(all(r["actual_cash_available"] == "UNKNOWN" for r in rows))

    def test_returned_opening_must_obey_planned_phase_even_at_horizon(self):
        self.assertEqual(opening_check("UNKNOWN", "2020-12-30"), "UNKNOWN")
        self.assertEqual(opening_check("2020-12-30", None, planned="2020-12-30", strict=True), "STOP")
        self.assertEqual(opening_check("2020-12-31", None, planned="2020-12-30", strict=True), "OUTSIDE_HORIZON")

    def test_synthetic_amounts_disposal_phases_and_exact_errors(self):
        cases = self.tables["synthetic_cases"]
        self.assertEqual([r["amount_micro"] for r in cases[:3]], [17_500_000] * 3)
        self.assertEqual(cases[3]["amount_micro"], 27_500_000)
        self.assertEqual((cases[4]["quantity_after_close"], cases[4]["amount_micro"]), (0, 17_500_000))
        phases = {r["phase"]: r for r in self.tables["cash_phases"]}
        self.assertEqual((phases["ON_PAYMENT_CLOSE"]["date"], phases["ON_PAYMENT_CLOSE"]["cash_for_trades_at_phase_micro"]),
                         ("2020-11-02", 0))
        self.assertEqual((phases["FIRST_SUBSEQUENT_OPEN"]["date"], phases["FIRST_SUBSEQUENT_OPEN"]["cash_for_trades_at_phase_micro"]),
                         ("2020-11-03", 17_500_000))
        self.assertEqual(phases["RIGHT_RETAINED_AT_HORIZON"]["open_right_micro"], 7_500_000)
        errors = [(r["rights_error_micro"], r["cash_error_micro"], r["nav_error_micro"]) for r in self.tables["cash_errors"]]
        self.assertEqual(errors, [(-17_500_000, 17_500_000, 0), (0, 17_500_000, 17_500_000), (17_500_000, 0, 17_500_000),
                                  (0, 17_500_000, 17_500_000), (17_500_000, 0, 17_500_000), (-7_500_000, 0, -7_500_000)])


if __name__ == "__main__":
    unittest.main()
