import json
import subprocess
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from adapter import PATHS, process
from controls import FE, MRK, PFE, evidence_example
from evidence import validate_evidence
from registry import load_registry, request_for
from run import build, verify_pins

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]


class TestActions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        common = verify_pins(ROOT)
        cls.registry = load_registry(ROOT, common)
        cls.tables, cls.documents = build(ROOT, PATHS, common)

    def actions(self, day, path="nominal"):
        return deepcopy(request_for(self.registry, path, day))

    def test_per_path_signals_full_grid_and_reference_hashes(self):
        expected = dict(daily_slices=252, keys=10319, events=152, no_source_row_keys=10167, dependent_stops=14,
                        plans_after_horizon=13)
        self.assertEqual(self.documents["status"]["paths"], {path: expected for path in PATHS})
        nominal = self.tables["nominal/daily_slices"]
        zero = self.tables["zero/daily_slices"]
        self.assertEqual(len({r["signal"] for r in nominal}), 12)
        self.assertEqual([r["slice_sha256"] for r in nominal], [r["slice_sha256"] for r in zero])

    def test_independent_paths_and_raw_rows(self):
        first = self.actions("2020-06-12")
        example = process(first)
        self.assertEqual(set(example["actions"]), {"universe", "coverage", "events"})
        original = deepcopy(first)
        self.assertEqual(example["actions"]["events"], sorted(first["events"], key=lambda row: row["security_id"]))
        example["actions"]["events"][0]["source_cash_usd"] = "99.0"
        self.assertEqual(first, original)
        second = self.actions("2020-06-12", "zero")
        for name in ("universe", "coverage", "events"):
            second[name].reverse()
        self.assertEqual(process(first), process(second))
        self.assertEqual(process(first)["actual_spendability"], "UNKNOWN")

    def test_full_zero_grid_cannot_lose_unwanted_issue(self):
        request = self.actions("2020-01-03")
        self.assertEqual(process(request)["actions"]["events"], [])
        removed = request["coverage"].pop()
        key = f"{request['signal']}/{request['date']}/{removed['security_id']}"
        self.assertEqual(process(request), {"status": "UNKNOWN", "issues": [{"key": key, "reason": "MISSING_COVERAGE"}]})

    def test_conflict_duplicate_and_wrong_block_stop(self):
        request = self.actions("2020-06-12")
        invalid = deepcopy(request)
        invalid["events"].pop()
        self.assertEqual(process(invalid)["issues"][0]["reason"], "COVERAGE_EVENT_MISMATCH")
        invalid = deepcopy(request)
        invalid["events"].append(invalid["events"][0].copy())
        self.assertEqual(process(invalid)["issues"][0]["reason"], "DUPLICATE_KEY/events")
        invalid = deepcopy(request)
        invalid["coverage"][0]["signal"] = "2020-04-30"
        self.assertEqual(process(invalid)["issues"][0]["reason"], "KEY_OUTSIDE_SLICE/coverage")
        invalid = self.actions("2020-02-06")
        next(row for row in invalid["events"] if row["security_id"] == FE)["source_cash_usd"] = "0.01"
        self.assertEqual(process(invalid)["issues"][0]["reason"], "CONFLICTING_SUPPORTED_AMOUNTS")

    def test_unresolved_cash_and_basis_propagate_year_tail_preserved(self):
        cash = process(self.actions("2020-06-12"))
        self.assertEqual(cash["status"], "OK")
        self.assertEqual([(r["status"], r["if_positive_position"]) for r in cash["diagnostics"]],
                         [("UNKNOWN", "STOP"), ("UNKNOWN", "STOP")])
        mrk = next(r for r in cash["actions"]["events"] if r["security_id"] == MRK)
        self.assertEqual((mrk["cash_per_share_usd"], mrk["source_cash_usd"], mrk["scheduled_date"]), ("", "0.0", ""))
        basis = process(self.actions("2020-11-17"))
        self.assertTrue(any(r["reason"] == "UNRESOLVED_BASIS" for r in basis["diagnostics"]))
        beyond = process(self.actions("2020-12-30"))
        self.assertEqual(beyond["diagnostics"][0]["planned"], "2021-01-14")

    def test_source_links_and_missing_fields(self):
        repairs = self.tables["repair_keys"]
        price = self.tables["source_reconciliation"]
        pfe = [r for r in price if r["security_id"] == PFE]
        self.assertEqual((len(repairs), sum(r["active_at_signal"] for r in repairs)), (14, 3))
        cash = [r for r in repairs if not r["unresolved_structure"]]
        self.assertTrue(all(r["missing_amount"] and r["missing_payment_plan"] and r["missing_event_evidence"] for r in cash))
        self.assertEqual(len(cash), 13)
        self.assertEqual((len(price), len(pfe), sum(r["event_rows"] == "0" for r in pfe)), (43, 30, 29))
        near = [r for r in self.tables["related_events"] if r["security_id"] == PFE and r["terms_status"] == "OK"]
        self.assertEqual([(r["date"], r["per_share_micro"]) for r in near],
                         [("2020-05-07", 380_000), ("2020-07-30", 380_000), ("2020-11-05", 380_000)])

    def test_original_rights_consumer_finishes_only_isolated_cases(self):
        for path in PATHS:
            examples = self.documents[f"{path}/compatibility"]
            self.assertEqual(examples["cash_gap_if_held"]["status"], "STOP")
            self.assertEqual(examples["pfe_if_held"]["status"], "STOP")
            self.assertTrue(any(row["security_id"] == PFE and row["amount_micro"] == 380_000
                                for row in examples["pfe_no_position_with_existing_right"]["rights"]))
            self.assertEqual(examples["pfe_payment_after_exit"]["paid_micro"], 380_000)
            self.assertEqual(examples["fe_non_session_plan"]["paid_micro"], 390_000)
            self.assertEqual(examples["year_edge"]["paid_micro"], 0)

    def proof(self, name="AMOUNT_ONLY"):
        case = deepcopy(next(row for row in self.documents["evidence_examples"]["cases"] if row["name"] == name))
        return self.actions(case["date"], case["path"]), case

    def verify_case(self, request, case):
        return validate_evidence(request, case["trusted_slice_sha256"], case["evidence"], case["as_of"],
                                 case["shares_before"], trusted_document=case["trusted_document"])

    def test_partial_amount_or_date_proof_keeps_cash_unknown_and_raw_actions(self):
        request, case = self.proof()
        ready = self.verify_case(request, case)
        self.assertEqual((ready["nav_right_micro"], ready["cash_recognized_from_claim_micro"]), (1_000_000, 0))
        self.assertEqual(ready["missing_fields"], ["scheduled_date"])
        self.assertEqual((ready["actual_payment"], ready["actual_spendability"], ready["active_register_status"]),
                         ("UNKNOWN", "UNKNOWN", "STOP"))
        self.assertFalse(ready["received_by_origin"])
        original = process(request)
        request["candidate_evidence"] = case["evidence"]
        self.assertEqual(original, process(request))
        planned = self.verify_case(*self.proof("PLAN_ONLY"))
        self.assertIsNone(planned["nav_right_micro"])
        self.assertEqual(planned["missing_fields"], ["amount"])
        both = self.verify_case(*self.proof("AMOUNT_AND_PLAN"))
        self.assertTrue(both["facts_ready_for_review"])
        self.assertEqual((both["cash_recognized_from_claim_micro"], both["next_gate"]), (0, "NEW_ADMISSION_REQUIRED"))

    def test_proof_checks_units_class_dates_versions_and_pin(self):
        for part, field, value, reason in (
            ("amount", "unit", "USD_CENTS_PER_SHARE", "WRONG_CASH_UNIT"),
            ("amount", "value", True, "INVALID_INTEGER/amount_micro_per_share"),
            ("key", "class_id", "US.CIK0000310158.PREFERRED", "WRONG_SECURITY_CLASS"),
            ("key", "date", "2020-06-11", "WRONG_PROOF_DATE_KEY"),
            ("source", "version", "OTHER", "DOCUMENT_PIN_MISMATCH/version"),
            ("source", "received", "2021-01-01", "DOCUMENT_NOT_AVAILABLE_AS_OF"),
            ("top", "register_sha256", "0" * 64, "WRONG_REGISTER_VERSION"),
            ("top", "slice_sha256", "0" * 64, "WRONG_PROOF_SLICE"),
            ("top", "kind", "BASIS_CHANGE", "WRONG_PROOF_ACTION_CLASS"),
        ):
            with self.subTest(field=field):
                request, case = self.proof()
                ev = case["evidence"]
                obj = ev["terms"]["amount"] if part == "amount" else ev if part == "top" else ev[part]
                obj[field] = value
                self.assertEqual(self.verify_case(request, case)["issues"][0]["reason"], reason)

    def test_proof_cannot_bypass_missing_coverage_or_reassign_to_other_issue(self):
        request, case = self.proof()
        request["coverage"].pop()
        self.assertEqual(self.verify_case(request, case)["issues"][0]["reason"], "MISSING_COVERAGE")
        request, case = self.proof()
        request["universe"][0]["ordinal"] = "444"
        self.assertEqual(self.verify_case(request, case)["issues"][0]["reason"], "TRUSTED_SLICE_MISMATCH")
        request, case = self.proof()
        case["evidence"]["key"]["security_id"] = "MISSING"
        self.assertEqual(self.verify_case(request, case)["issues"][0]["reason"], "TARGET_NOT_REGISTERED")
        known = self.actions("2020-02-06")
        evidence = evidence_example(known, FE, "CASH_DIVIDEND", case["evidence"]["terms"])
        result = validate_evidence(known, process(known)["slice_sha256"], evidence, "2020-12-31", 1,
                                   trusted_document=evidence["source"])
        self.assertEqual(result["issues"][0]["reason"], "TARGET_ALREADY_SUPPORTED")

    def test_basis_candidate_needs_exact_components_and_no_production_upgrade(self):
        request, case = self.proof("BASIS_CANDIDATE")
        self.assertEqual(self.verify_case(request, case)["position_and_price_basis_review"], "REQUIRED")
        self.assertTrue(any(r["reason"] == "UNRESOLVED_BASIS" for r in process(request)["diagnostics"]))
        leg = case["evidence"]["terms"]["components"][0]
        leg["denominator"] = 0
        self.assertEqual(self.verify_case(request, case)["issues"][0]["reason"], "INVALID_INTEGER/share_denominator")
        leg["denominator"] = 3
        self.assertEqual(self.verify_case(request, case)["issues"][0]["reason"], "MISSING_OR_INVALID/fraction_rule")
        leg["fraction_rule"] = "SYNTHETIC_CASH_IN_LIEU"
        self.assertEqual(self.verify_case(request, case)["status"], "OK")
        case["evidence"]["terms"]["classification"] = "DISTRIBUTION"
        self.assertEqual(self.verify_case(request, case)["issues"][0]["reason"], "MISSING_DISTRIBUTION_COMPONENTS")

    def test_command_writes_one_requested_path_without_other_output(self):
        for path, other in (("nominal", "zero"), ("zero", "nominal")):
            with self.subTest(path=path), TemporaryDirectory() as work:
                output = Path(work) / "out"
                cmd = (sys.executable, "-I", "-B", str(HERE / "run.py"), str(ROOT), str(output), "--path", path)
                result = subprocess.run(cmd, capture_output=True, text=True, check=False)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertFalse((output / other).exists())
                self.assertTrue((output / path / "daily_slices.csv").is_file())
                status = json.loads((output / "status.json").read_text())
                self.assertEqual(status["paths"].keys(), {path})
                self.assertEqual(status["annual_slots"], "NOT_GRANTED")

    def test_command_preserves_stop_on_missing_pinned_source(self):
        with TemporaryDirectory() as work:
            output = Path(work) / "out"
            cmd = (sys.executable, "-I", "-B", str(HERE / "run.py"), work, str(output))
            result = subprocess.run(cmd, capture_output=True, text=True, check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(list(path.name for path in output.iterdir()), ["status.json"])
            status = json.loads((output / "status.json").read_text())
            self.assertEqual((status["calculation"], status["result"]), ("STOP", "UNKNOWN"))


if __name__ == "__main__":
    unittest.main()
