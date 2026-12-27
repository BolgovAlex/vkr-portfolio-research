import json
import subprocess
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from adapter import process
from annual import fixture, indexed_slices
from run import build, verify_pins

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
FE = "CUSIP.337932107"
COST = "CUSIP.22160K105"
PFE = "CUSIP.717081103"
DTE = "CUSIP.233331107"
MDLZ = "CUSIP.609207105"


class TestAnnualRights(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        common = verify_pins(ROOT)
        cls.tables, cls.documents = build(ROOT, common)
        _, days, date_signals, universe, coverage, events, _, _ = indexed_slices(ROOT, common)
        cls.slices = days, date_signals, universe, coverage, events

    def request(self, day, stock=None, rights=()):
        return deepcopy(fixture(day, *self.slices, stock or {}, rights))

    def test_calendar_and_registered_counts(self):
        status = self.documents["status"]
        expected = dict(sessions=252, signals=12, coverage_keys=10319, no_source_row_keys=10167, events=152,
                        supported=138, modeled_payout_within_horizon=125, after_horizon=13,
                        after_horizon_micro_sum_one_share_per_event=9_050_000, known_with_next_signal=119,
                        open_after_nearest_signal=83, paid_by_nearest_signal=36, non_session_plan_rolls=4,
                        max_advance_cash_micro_per_share=2_600_000, max_advance_cash_signal="2020-11-30")
        self.assertEqual({key: status[key] for key in expected}, expected)
        months = self.tables["monthly"]
        self.assertEqual(sum(r["registered_events"] for r in months), 152)
        self.assertEqual(sum(r["model_payouts_in_month"] for r in months), 125)
        self.assertEqual(months[-1]["known_open_at_month_end"], 13)

    def test_no_source_row_requires_full_coverage(self):
        request = self.request("2020-01-03")
        result = process(request)
        self.assertEqual((result["status"], result["registered_events"], result["earned"]), ("OK", 0, []))
        removed = request["coverage"].pop()
        result = process(request)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["issues"], [{"key": f"2020-01-03/{removed['security_id']}", "reason": "MISSING_COVERAGE"}])

    def test_conflicting_count_out_of_grid_and_repeated_event_stop(self):
        request = self.request("2020-02-06")
        invalid = deepcopy(request)
        invalid["events"].pop()
        self.assertEqual(process(invalid)["issues"][0]["reason"], "COVERAGE_EVENT_MISMATCH")
        invalid = deepcopy(request)
        invalid["events"].append(invalid["events"][0])
        self.assertEqual(process(invalid)["issues"][0]["reason"], "DUPLICATE_KEY/events")
        invalid = deepcopy(request)
        invalid["events"][0]["date"] = "2020-02-07"
        self.assertEqual(process(invalid)["status"], "STOP")
        self.assertEqual(process(self.request("2020-02-06", {"UNSEEN": 1}))["status"], "UNKNOWN")

    def test_pretrade_grant_zero_right_and_immutable_deterministic_input(self):
        request = self.request("2020-02-06", {FE: 2})
        original = deepcopy(request)
        result = process(request)
        self.assertEqual(request, original)
        self.assertEqual(result["earned_micro"], 780_000)
        self.assertEqual([(r["security_id"], r["amount_micro"]) for r in result["earned"]], [(COST, 0), (FE, 780_000)])
        self.assertEqual(result["paid"], [])
        reversed_order = deepcopy(request)
        for key in ("universe", "coverage", "events"):
            reversed_order[key].reverse()
        self.assertEqual(result, process(reversed_order))
        result["rights"][0]["amount_micro"] = 1
        self.assertEqual(request, original)

    def test_weekend_payout_survives_sale_and_applies_to_zero_claim(self):
        for amount in (0, 68_250_000):
            fe = {"security_id": FE, "origin": "2020-02-06", "planned": "2020-03-01", "amount_micro": amount}
            feb = process(self.request("2020-02-28", rights=(fe,)))
            self.assertIn(fe, feb["rights"])
            self.assertEqual(feb["paid_micro"], 0)
            request = self.request("2020-03-02", rights=(fe,))
            self.assertEqual(request["account"]["stock"], {})
            march = process(request)
            self.assertEqual((march["paid_micro"], march["rights"], march["paid"]), (amount, [], [fe]))
            self.assertEqual(march["actual_payment_date"], "UNKNOWN")
            self.assertEqual(march["actual_spendability"], "UNKNOWN")
            stale = process(self.request("2020-03-03", rights=(fe,)))
            self.assertEqual(stale["issues"][0]["reason"], "RIGHT_DUE_BY_PREVIOUS_CLOSE")

    def test_same_close_grant_and_settlement_are_two_flows(self):
        request = self.request("2020-02-06", {FE: 1})
        for event in request["events"]:
            if event["security_id"] == FE:
                event["scheduled_date"] = request["date"]
        result = process(request)
        self.assertEqual((result["earned_micro"], result["paid_micro"]), (390_000, 390_000))
        self.assertEqual(result["paid"], [r for r in result["earned"] if r["security_id"] == FE])
        self.assertEqual([r["security_id"] for r in result["rights"]], [COST])

    def test_year_edge_preserves_original_planned_date(self):
        result = process(self.request("2020-12-30", {MDLZ: 1}))
        self.assertEqual([r for r in result["rights"] if r["security_id"] == MDLZ], [
            {"security_id": MDLZ, "origin": "2020-12-30", "planned": "2021-01-14", "amount_micro": 315_000}
        ])
        self.assertEqual(result["paid"], [])
        self.assertEqual(result["paid_micro"], 0)

    def test_unresolved_cash_and_basis_only_block_positive_pretrade_quantity(self):
        for day, sid, reason in (("2020-03-13", DTE, "UNSUPPORTED_EVENT_TERMS"), ("2020-11-17", PFE, "UNRESOLVED_BASIS")):
            zero = process(self.request(day))
            one = process(self.request(day, {sid: 1}))
            self.assertEqual(zero["status"], "OK")
            self.assertFalse(any(row["security_id"] == sid for row in zero["earned"]))
            self.assertEqual(zero["diagnostics"][0]["status"], "UNKNOWN")
            self.assertEqual(one, {"status": "STOP", "issues": [{"key": f"{day}/{sid}", "reason": reason}]})
        entries = self.tables["dependencies"]
        self.assertEqual(len(entries), 14)
        self.assertEqual(sum(r["active_at_signal"] for r in entries), 3)
        self.assertTrue(all(r["zero_shares_status"] == "OK" and r["one_share_status"] == "STOP" for r in entries))

    def test_zero_pfe_position_preserves_earlier_open_dividend(self):
        earlier = {"security_id": PFE, "origin": "2020-11-05", "planned": "2020-12-01", "amount_micro": 380_000}
        split_date = process(self.request("2020-11-17", rights=(earlier,)))
        self.assertEqual(split_date["status"], "OK")
        self.assertTrue(all(row["security_id"] != PFE for row in split_date["earned"]))
        self.assertEqual([row for row in split_date["rights"] if row["security_id"] == PFE], [earlier])
        self.assertEqual(split_date["diagnostics"][0]["reason"], "UNRESOLVED_BASIS")
        payment_date = process(self.request("2020-12-01", rights=(earlier,)))
        self.assertIn(earlier, payment_date["paid"])
        self.assertEqual(payment_date["paid_micro"], 380_000)

    def test_current_cash_terms_missing_and_account_conflicts(self):
        request = self.request("2020-02-06", {FE: 1})
        inconsistent = deepcopy(request)
        inconsistent["account"]["nav_micro"] -= 1
        self.assertEqual(process(inconsistent)["issues"][0]["reason"], "NAV_MISMATCH")
        bad_book = deepcopy(request)
        bad_book["account"]["date"] = "2020-02-04"
        self.assertEqual(process(bad_book)["status"], "STOP")
        for row in request["events"]:
            if row["security_id"] == FE:
                row["cash_per_share_usd"] = ""
        self.assertEqual(process(request), {"status": "UNKNOWN", "issues": [
            {"key": f"2020-02-06/{FE}", "reason": "MISSING_DIVIDEND_TERMS"}
        ]})

    def test_wait_extremes_february_and_march_controls(self):
        status = self.documents["status"]
        self.assertEqual((status["max_wait_sessions_within_horizon"], status["max_wait_calendar_days_within_horizon"]), (26, 38))
        rolled = [(r["symbol"], r["planned_date"], r["first_model_close"]) for r in self.tables["register"]
                  if r.get("rollover_calendar_days")]
        self.assertEqual(rolled, [("FE", "2020-03-01", "2020-03-02"), ("D", "2020-06-20", "2020-06-22"),
                                  ("D", "2020-09-20", "2020-09-21"), ("D", "2020-12-20", "2020-12-21")])
        control = self.documents["control"]
        self.assertEqual((control["feb_right_rows"], control["march_record_rows"], control["march_register_hashes"]), (36, 66, 22))
        self.assertEqual([control["books"][m]["fe_paid_micro"] for m in "HBM"], [68_250_000, 0, 64_350_000])
        self.assertEqual([control["books"][m]["march_end_open_micro"] for m in "HBM"], [69_205_000, 89_640_000, 70_720_000])

    def test_missing_pinned_file_emits_only_unknown_status(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            result = subprocess.run((sys.executable, "-I", "-B", str(HERE / "run.py"), tmp, str(out)),
                                    capture_output=True, text=True, check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual([path.name for path in out.iterdir()], ["status.json"])
            status = json.loads((out / "status.json").read_text())
            self.assertEqual((status["calculation"], status["result"], status["annual_slots"]),
                             ("STOP", "UNKNOWN", "NOT_GRANTED"))
