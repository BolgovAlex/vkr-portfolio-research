import hashlib
import json
import subprocess
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from adapter import AUTHORIZATION, CHANGE_FIELDS, PINS, Refusal, canonical_sha256, propose, propose_synthetic, validate_proposal
from audit import original_events, verify_boundary
from examples import CARRY, PROBE, SELL
from run import build, verify_pins

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]


class TestConditionalDividends(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        common = verify_pins(ROOT)
        cls.tables, cls.documents, cls.chapter = build(ROOT, common)
        cls.original, _ = original_events(ROOT, common)

    def market_fixture(self):
        sample = self.documents["nominal/proposals"][0]
        return deepcopy(sample["request"]), deepcopy(sample["response"])

    def test_hash_defines_canonical_utf8_and_rejects_nonfinite(self):
        expected = hashlib.sha256('{"a":"право","b":1}'.encode("utf-8")).hexdigest()
        self.assertEqual(expected, canonical_sha256({"b": 1, "a": "право"}))
        request, _ = self.market_fixture()
        request["assumption"]["historical_share_usd"] = float("nan")
        self.assertEqual(propose(request)["issues"][0]["reason"], "INVALID_HASH_INPUT")

    def test_full_scope_and_identical_terms_independent_paths(self):
        status = self.documents["status"]
        self.assertTrue(status["same_proposal_terms_across_paths"])
        nominal = self.documents["nominal/proposals"]
        zero = self.documents["zero/proposals"]
        self.assertEqual([r["response"] for r in nominal], [r["response"] for r in zero])
        self.assertEqual({r["response"]["key"] for r in nominal}, PINS.keys())
        for path, stats in status["paths"].items():
            self.assertEqual((stats["rows"], stats["proposal_targets"], stats["outside_proposal_scope"],
                              stats["untouched_dependent_stops"], stats["allowed_proposed_cells"], stats["protected_cells"]),
                             (152, 3, 149, 11, 27, 3165))
            self.assertEqual(stats["baseline_sha256_before"], stats["baseline_sha256_after"])
            self.assertEqual(stats["protected_unknowns_by_field"],
                             {"actual_payment": 152, "cash_available": 152, "pay_after_window": 11, "pay_after_year": 11})
            rows = self.tables[f"{path}/registry_scope"]
            self.assertTrue(all(row["baseline_actual_payment"] == row["baseline_cash_available"] == "UNKNOWN" for row in rows))
            self.assertEqual(sum(r["proposal_field_count"] == 9 for r in rows), 3)

    def test_proposal_has_only_approved_fields_and_keeps_raw_original(self):
        for record in self.documents["nominal/proposals"]:
            request, response = deepcopy(record["request"]), record["response"]
            untouched = deepcopy(request)
            prepared = propose(request)
            self.assertEqual(prepared, response)
            self.assertEqual(request, untouched)
            self.assertEqual(prepared["authorization"], AUTHORIZATION)
            self.assertEqual(prepared["changes"].keys(), CHANGE_FIELDS)
            self.assertEqual(prepared["original_sha256"], request["assumption"]["event_sha256"])
            self.assertEqual(prepared["assumption_sha256"], canonical_sha256(request["assumption"]))
            self.assertEqual(request["original"]["source_cash_usd"], "0.0")
            self.assertEqual(request["original"]["usability"], "STOP")
            change = prepared["changes"]
            self.assertEqual(change["source_cash_usd"], change["cash_per_share_usd"])
            self.assertEqual(change["pay_after_window"], "1")
            self.assertEqual(change["pay_after_year"], "1" if change["scheduled_date"] > "2020-12-30" else "0")
        self.assertEqual(self.documents["nominal/proposals"][1]["published_terms"]["ex_scope"], "OTHER_VENUE_SAME_ISIN")

    def test_strict_refusal_for_wrong_key_origin_or_assumption_version(self):
        for group, field, value, reason in (
            ("original", "security_id", "OTHER", "KEY_MISMATCH"),
            ("original", "cash_available", "SIMULATED", "ORIGINAL_VERSION_MISMATCH"),
            ("assumption", "historical_share_usd", "0.61" + "0", "ASSUMPTION_VERSION_MISMATCH"),
            ("assumption", "scheduled", "2020-07-08", "ASSUMPTION_VERSION_MISMATCH"),
            ("assumption", "close_sha256", "0" * 64, "ASSUMPTION_VERSION_MISMATCH"),
        ):
            with self.subTest(field=field):
                request, _ = self.market_fixture()
                request[group][field] = value
                self.assertEqual(propose(request)["issues"][0]["reason"], reason)
        request, _ = self.market_fixture()
        for record in (request, request["original"], request["assumption"]):
            record["security_id"] = "CUSIP.UNKNOWN"
        self.assertEqual(propose(request)["issues"][0]["reason"], "KEY_OUTSIDE_PINNED_SCENARIO")

    def test_result_boundary_rejects_unauthorized_fields_and_values(self):
        request, result = self.market_fixture()
        self.assertEqual(validate_proposal(request, result)["status"], "OK")
        invalid = deepcopy(result)
        invalid["changes"]["cash_available"] = "YES"
        self.assertEqual(validate_proposal(request, invalid)["issues"][0]["reason"], "UNAPPROVED_CHANGE_SET")
        invalid = deepcopy(result)
        invalid["changes"]["source_cash_usd"] = "0.0"
        self.assertEqual(validate_proposal(request, invalid)["issues"][0]["reason"], "CHANGE_VALUE_MISMATCH")
        invalid = deepcopy(result)
        invalid["authorization"] = "GRANTED"
        self.assertEqual(validate_proposal(request, invalid)["issues"][0]["reason"], "PROPOSAL_MISMATCH/authorization")
        invalid = deepcopy(result)
        invalid["assumption_sha256"] = "9" * 64
        self.assertEqual(validate_proposal(request, invalid)["issues"][0]["reason"], "PROPOSAL_MISMATCH/assumption_sha256")

    def test_incomplete_duplicate_wrong_path_and_changed_other_original_stop(self):
        rows = deepcopy(self.original)
        records = deepcopy(self.documents["nominal/proposals"])
        with self.assertRaisesRegex(Refusal, "MISSING_SCENARIO_PROPOSAL"):
            verify_boundary(rows, records[:-1], "nominal")
        with self.assertRaisesRegex(Refusal, "DUPLICATE_PROPOSAL"):
            verify_boundary(rows, records + records[:1], "nominal")
        with self.assertRaisesRegex(Refusal, "WRONG_PROPOSAL_PATH"):
            verify_boundary(rows, records, "zero")
        rows[0]["actual_payment"] = "FICTITIOUS_VALUE"
        with self.assertRaisesRegex(Refusal, "BASE_REGISTER_VERSION_MISMATCH"):
            verify_boundary(rows, records, "nominal")

    def test_no_market_key_in_synthetic_proposal(self):
        request, response = self.market_fixture()
        edge = PINS[response["key"]][1]
        returned = propose_synthetic(request, response["assumption_sha256"], edge)
        self.assertEqual(returned["issues"][0]["reason"], "EXPECTED_SYNTHETIC_ISSUE")
        sample = self.documents["synthetic"]["proposals"][0]
        self.assertEqual(propose(sample["request"])["issues"][0]["reason"], "KEY_OUTSIDE_PINNED_SCENARIO")

    def test_synthetic_zero_and_raw_amount_conflict(self):
        examples = self.documents["synthetic"]
        no_position = examples["no_position"]
        self.assertEqual(no_position["response"]["earned_micro"], 0)
        self.assertEqual(no_position["response"]["account"]["rights"], [
            {"security_id": SELL, "origin": "2020-07-15", "planned": "2020-07-16", "amount_micro": 0}
        ])
        self.assertEqual(examples["rejected_mixed_raw"]["issues"][0]["reason"], "CONFLICTING_SUPPORTED_AMOUNTS")

    def test_synthetic_sale_and_next_execution_pay_do_not_add_income_twice(self):
        example = self.documents["synthetic"]
        sold = example["sale_on_ex"]["response"]
        paid = example["next_execution_day_payment"]["response"]
        self.assertEqual(sold["account"]["stock"], {})
        self.assertEqual((sold["earned_micro"], sold["paid_micro"], paid["earned_micro"], paid["paid_micro"]),
                         (3_000_000, 0, 0, 3_000_000))
        self.assertEqual(sold["account"]["nav_micro"], paid["account"]["nav_micro"])
        self.assertEqual(paid["account"]["rights"], [])
        execution = example["funded_execution_and_payment"]["response"]
        self.assertEqual(execution["account"]["stock"], {PROBE: 1})
        self.assertEqual((execution["paid_micro"], execution["earned_micro"], execution["cost_micro"]), (3_000_000, 0, 300))
        self.assertEqual(execution["account"]["nav_micro"], paid["account"]["nav_micro"] - 300)
        gate = example["reserve_gate"]
        self.assertEqual((gate["opening_cash_micro"], gate["required_reserve_micro"], gate["closing_cash_micro"]),
                         (19_000_000, 20_006_000, 22_000_000))
        self.assertEqual((gate["affordable_lots_before_trades"], gate["incorrect_lots_if_credit_used_before_trades"]), (0, 1))
        self.assertEqual(gate["refusal"]["status"], "STOP")
        self.assertEqual(example["double_recording"]["refusal"]["issues"][0]["key"], "income.rights")

    def test_synthetic_buy_uses_pretrade_quantity_and_keeps_future_plan(self):
        examples = self.documents["synthetic"]
        bought, cutoff = (examples[name]["response"] for name in ("buy_on_ex", "year_edge"))
        self.assertEqual((bought["earned_micro"], cutoff["earned_micro"], cutoff["paid_micro"]), (900_000, 0, 0))
        self.assertEqual(cutoff["account"]["stock"], {CARRY: 9})
        self.assertEqual(cutoff["account"]["rights"], [
            {"security_id": CARRY, "origin": "2020-12-29", "planned": "2021-01-15", "amount_micro": 900_000}
        ])
        self.assertEqual(examples["opening_right_past_horizon"], "UNKNOWN_PAYMENT_SESSION")

    def test_delays_and_exposure_fit_observed_calendar(self):
        rows = self.tables["delay_scenarios"]
        fields = ("model_pay_close", "pending_closes_through_horizon", "open_right_exposure_usd_sessions")
        self.assertEqual([tuple(r[k] for k in fields) for r in rows], [
            ("2020-07-07", 16, "976"), ("2020-07-08", 17, "1037"), ("2020-07-14", 21, "1281"),
            ("2020-11-02", 17, "884"), ("2020-11-03", 18, "936"), ("2020-11-09", 22, "1144"),
            ("UNKNOWN", 12, "780"), ("UNKNOWN", 12, "780"), ("UNKNOWN", 12, "780"),
        ])
        self.assertTrue(all(r["year_end_open_right_micro"] == 65_000_000 and r["full_wait_sessions"] == "UNKNOWN" for r in rows[-3:]))

    def test_timing_at_signal_and_execution_keeps_same_reserve(self):
        markers = self.tables["decision_cash_markers"]
        self.assertEqual(len(markers), 3 * 3 * 12 * 3)
        self.assertTrue(all(r["reserve_cash_delta_vs_on_time_micro"] == 0 for r in markers))
        affected = [r for r in markers if r["cash_delta_vs_on_time_micro"]]
        self.assertEqual([(r["symbol"], r["delay_sessions"], r["phase"], r["date"], r["cash_delta_vs_on_time_micro"]) for r in affected],
                         [("T", 1, "EXECUTION_CLOSE", "2020-11-02", -52_000_000),
                          ("T", 5, "EXECUTION_CLOSE", "2020-11-02", -52_000_000)])

    def test_missing_pinned_input_reports_stop_and_unknown(self):
        with TemporaryDirectory() as work:
            out = Path(work) / "out"
            cmd = (sys.executable, "-I", "-B", str(HERE / "run.py"), work, str(out))
            executed = subprocess.run(cmd, check=False, capture_output=True, text=True)
            self.assertNotEqual(executed.returncode, 0)
            self.assertEqual([p.name for p in out.iterdir()], ["status.json"])
            status = json.loads((out / "status.json").read_text())
            self.assertEqual((status["calculation"], status["result"], status["annual_slots"]),
                             ("STOP", "UNKNOWN", "NOT_GRANTED"))


if __name__ == "__main__":
    unittest.main()
