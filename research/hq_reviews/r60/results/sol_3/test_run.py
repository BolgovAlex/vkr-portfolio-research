import json
import subprocess
import sys
import unittest
from collections import Counter
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from adapter import process, sha256_row
from examples import CARRY, SELL
from run import build, verify_pins

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]


class TestDividendTerms(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables, cls.documents, cls.chapter = build(ROOT, verify_pins(ROOT))

    def fixture(self, index=0):
        return deepcopy(self.documents["synthetic"]["proofs"][index]["request"])

    def resign(self, request):
        evidence = request["evidence"]
        evidence["pin"]["row_sha256"] = sha256_row(evidence["row"])
        return request

    def test_reached_path_conditions_and_real_stops(self):
        data = self.tables["dependencies"]
        self.assertEqual(len(data), 14)
        self.assertEqual(Counter(r["applicability"] for r in data),
                         {"ZERO_AFTER_EXIT": 6, "ZERO_WITHOUT_ENTRY": 5, "NEEDED_IF_HELD": 3})
        pfe = next(r for r in data if r["symbol"] == "PFE")
        self.assertEqual((pfe["action_type"], pfe["pre_ex_quantity_on_reached_path"], pfe["witness_session"],
                          pfe["if_positive_position"]), ("splits", "0", "2020-07-01", "STOP_BASIS"))
        sept = next(r for r in data if r["symbol"] == "MRK" and r["date"] == "2020-09-14")
        self.assertEqual(sept["earlier_gate_status"], "UNKNOWN")
        self.assertTrue(all(r["status"] == "STOP" and "candidate" not in r and r["issues"]
                            for r in self.documents["real_validation"]))

    def test_three_exact_calendar_intervals(self):
        rows = self.tables["payment_timing"]
        fields = ("model_pay_close", "first_later_session_open", "first_signal_with_model_cash",
                  "first_execution_with_model_cash", "pending_closes_in_scope", "pending_signal_dates")
        self.assertEqual([tuple(r[k] for k in fields) for r in rows], [
            ("2020-07-07", "2020-07-08", "2020-07-31", "2020-08-03", 16, 1),
            ("2020-11-02", "2020-11-03", "2020-11-30", "2020-12-01", 17, 1),
            ("UNKNOWN", "UNKNOWN", "UNKNOWN", "UNKNOWN", 12, 0),
        ])
        self.assertEqual(rows[1]["pay_on_execution_of_prior_signal"], "2020-10-30")
        self.assertEqual(rows[2]["pending_closes_until_payment"], "UNKNOWN")
        self.assertEqual([r["year_end_open_right_coefficient"] for r in rows], [0, 0, 1])
        self.assertEqual([r["incorrect_pay_open_credit_coefficient"] for r in rows], [1, 1, 0])
        self.assertEqual([r["per_share_micro"] for r in rows], ["UNKNOWN"] * 3)

    def test_coefficient_conservation_and_cash_phase(self):
        detail = self.tables["timing_coefficients"]
        for total in self.tables["payment_timing"]:
            rows = [r for r in detail if r["key"] == total["key"]]
            self.assertEqual(sum(r["open_right_at_close_coefficient"] for r in rows), total["pending_closes_in_scope"])
            self.assertEqual(sum(r["premature_cash_at_signal_coefficient"] or 0 for r in rows), total["pending_signal_dates"])
            self.assertTrue(all(r["close"] <= "2020-12-30" and
                                r["open_right_at_close_coefficient"] + r["cumulative_credit_at_close_coefficient"] == 1 for r in rows))
        oct_t = {r["close"]: r for r in detail if r["symbol"] == "T"}
        self.assertEqual((oct_t["2020-11-02"]["cash_credited_before_session_coefficient"],
                          oct_t["2020-11-02"]["cash_credit_at_close_coefficient"],
                          oct_t["2020-11-03"]["cash_credited_before_session_coefficient"]), (0, 1, 1))

    def test_reference_fields_are_locator_only(self):
        requests = self.documents["next_evidence"]
        self.assertEqual([r["d20_row"] for r in requests["exact_rows"]], [22, 37, 49])
        self.assertEqual(requests["d21_matches"], 0)
        self.assertTrue(all(r["admission"] == "NOT_GRANTED" and r["amount"] == "UNKNOWN"
                            and "gross_per_historical_share" in r["missing_fields"] for r in requests["exact_rows"]))
        for row in self.documents["real_validation"]:
            if row.get("locator_plan"):
                self.assertEqual(row["admitted_pay_plan"], "UNKNOWN")
                self.assertIn("scheduled_pay_date", row["identified_reference_fields"])

    def test_nominal_amount_uses_raw_conversion_once_and_preserves_input(self):
        request = self.fixture()
        original = deepcopy(request)
        answer = process(request)
        self.assertEqual(answer["amount_micro_per_historical_share"], 250_000)
        self.assertEqual(answer["candidate"]["cash_per_share_usd"], "0.25")
        self.assertEqual(answer["candidate"]["cash_available"], "UNKNOWN")
        self.assertEqual(request, original)
        request["evidence"]["row"]["gross_per_historical_share"] = "0.50"
        self.assertEqual(process(self.resign(request))["issues"][0]["reason"], "LEGACY_NOMINAL_MISMATCH")
        request["evidence"]["row"]["provider_legacy_nominal_usd"] = "0.50"
        self.assertEqual(process(self.resign(request))["issues"][0]["reason"], "RAW_TO_HISTORICAL_MISMATCH")
        already_nominal = self.fixture(1)
        already_nominal["evidence"]["provider_basis"]["raw_to_historical_numerator"] = 2
        self.assertEqual(process(already_nominal)["issues"][0]["reason"], "ALREADY_HISTORICAL_RESCALING")

    def test_proof_checks_exact_issue_class_dates_publication_and_currency(self):
        for field, value, reason in (
            ("symbol", "OTHER", "WRONG_ISSUE_OR_EX_DATE"), ("security_id", CARRY, "WRONG_ISSUE_OR_EX_DATE"),
            ("class", "PREFERRED", "WRONG_SECURITY_CLASS"), ("ex_date", "2020-06-11", "WRONG_ISSUE_OR_EX_DATE"),
            ("currency", "CAD", "WRONG_CURRENCY_OR_SHARE_BASIS"), ("scheduled_pay_date", "2020-06-11", "PLAN_BEFORE_EX"),
            ("document_publication_date", "2020-06-13", "PROOF_NOT_AVAILABLE_AS_OF"),
            ("gross_per_historical_share", "0.2500001", "SUB_MICRO_DIVIDEND_AMOUNT"),
        ):
            with self.subTest(field=field):
                request = self.fixture()
                request["evidence"]["row"][field] = value
                self.assertEqual(process(self.resign(request))["issues"][0]["reason"], reason)
        request = self.fixture()
        request["evidence"]["row"]["symbol"] = "MUTATED"
        self.assertEqual(process(request)["issues"][0]["reason"], "SOURCE_ROW_HASH_MISMATCH")
        request = self.fixture()
        request["evidence"]["schema"] = "OTHER"
        self.assertEqual(process(request)["issues"][0]["reason"], "WRONG_PROOF_SCOPE_OR_VERSION")

    def test_missing_nominal_terms_and_verified_zero_are_distinct(self):
        request = self.fixture()
        request["evidence"]["row"]["gross_per_historical_share"] = ""
        missing = process(self.resign(request))
        self.assertEqual((missing["status"], missing["missing_fields"]), ("UNKNOWN", ["gross_per_historical_share"]))
        request = self.fixture()
        for column in ("gross_per_historical_share", "provider_raw_usd", "provider_legacy_nominal_usd"):
            request["evidence"]["row"][column] = "0"
        zero = process(self.resign(request))
        self.assertEqual((zero["status"], zero["amount_micro_per_historical_share"]), ("OK", 0))

    def test_real_id_cannot_be_promoted_with_synthetic_evidence(self):
        request = self.fixture()
        sid = "CUSIP.58933Y105"
        request["security_id"] = request["original"]["security_id"] = request["evidence"]["row"]["security_id"] = sid
        answer = process(self.resign(request))
        self.assertEqual(answer["status"], "STOP")
        self.assertNotIn("candidate", answer)
        self.assertEqual(answer["admitted_amount_per_share"], "UNKNOWN")

    def test_sale_and_payment_preserve_right_and_payment_does_not_add_nav(self):
        sale = self.documents["synthetic"]["sale_on_ex"]
        a, b = (sale[k]["result"]["account"] for k in ("ex", "pay_close"))
        self.assertEqual(a["stock"], {})
        self.assertEqual(a["rights"], [dict(security_id=SELL, origin="2020-06-12", planned="2020-06-14", amount_micro=2_500_000)])
        self.assertEqual((b["cash_micro"], b["rights"], b["nav_micro"]), (12_000_000, [], a["nav_micro"]))
        self.assertEqual((sale["required_reserve_micro"], sale["lawful_lots_before_pay"], sale["premature_lots_if_cash_released_at_open"]),
                         (10_003_000, 0, 1))
        self.assertEqual(sale["same_day_order_refusal"]["status"], "STOP")
        self.assertEqual(sale["duplicate_claim_nav_micro"], b["nav_micro"] + 2_500_000)
        self.assertEqual((sale["duplicate_claim_refusal"]["status"], sale["duplicate_grant_refusal"]["status"]), ("STOP", "STOP"))

    def test_year_edge_applies_only_to_shares_before_purchase(self):
        edge = self.documents["synthetic"]["buy_on_ex_year_edge"]
        result = edge["cutoff"]["result"]
        self.assertEqual(result["account"]["stock"], {CARRY: 5})
        self.assertEqual(result["account"]["rights"], [dict(security_id=CARRY, origin="2020-12-29", planned="2021-01-08",
                                                           amount_micro=375_000)])
        self.assertEqual((result["paid_micro"], edge["end_shares_right_overstatement_micro"]), (0, 250_000))
        self.assertEqual(edge["full_horizon_model_payment"], "UNKNOWN")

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
