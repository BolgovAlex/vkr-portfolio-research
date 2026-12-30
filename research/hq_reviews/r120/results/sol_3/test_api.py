from copy import deepcopy
from fractions import Fraction
import csv
import json
from pathlib import Path
from unittest import TestCase

from api import FE, T, UNKNOWN, apply_strict_fe, build_patches


ROLE = Path(__file__).resolve().parent
SHARED = ROLE.parents[1] / "shared"


def csv_rows(name):
    with (SHARED / f"{name}.csv").open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


class DocumentTests(TestCase):
    def setUp(self):
        self.needs = csv_rows("needs")
        self.candidate = csv_rows("candidate")
        self.strict = csv_rows("strict_fe")
        self.sources = json.loads((ROLE / "evidence.json").read_text(encoding="utf-8"))["sources"]

    def _patches(self):
        return build_patches(self.needs, self.candidate, self.sources)

    def test_patch_uses_exact_cases_and_only_event_document_fields(self):
        rows = self._patches()
        self.assertEqual(len({(r["case_id"], r["field"]) for r in rows}), 10)
        fe = {r["field"]: r for r in rows if r["case_id"] == FE}
        self.assertEqual(fe["record_date"]["old"], UNKNOWN)
        self.assertEqual(fe["record_date"]["new"], "2020-02-07")
        self.assertEqual(fe["due_date"]["new"], "2020-03-01")
        self.assertEqual(fe["rate_usd"]["new"], "0.39")
        self.assertEqual(fe["rate_usd"]["known_at"], "2019-11-08T16:30:00-05:00")
        self.assertEqual(fe["rate_usd"]["scope"], "RETROSPECTIVE")
        self.assertEqual(fe["ex_primary"]["status"], UNKNOWN)
        self.assertEqual(fe["issuer_paid_date"]["new"], UNKNOWN)
        self.assertTrue(all(r["new"] == UNKNOWN for r in rows if r["case_id"] == T))

    def test_wrong_issue_day_official_source_and_preferred_class_are_rejected(self):
        replacements = [
            ("issue", "3"), ("case_id", T), ("document_date", "2019-11-09"),
            ("url", "https://www.sec.gov/"), ("instrument", "PREFERRED"),
            ("known_at", "2020-01-03T08:30:00-05:00"),
        ]
        for field, value in replacements:
            with self.subTest(field=field):
                sources = deepcopy(self.sources)
                sources[0][field] = value
                with self.assertRaisesRegex(ValueError, "SOURCE_"):
                    build_patches(self.needs, self.candidate, sources)

    def test_period_statement_cannot_supply_a_specific_payment_day(self):
        self.sources[2]["fields"]["due_date"] = "2020-11-02"
        with self.assertRaisesRegex(ValueError, "SOURCE_FIELD_NOT_PROVEN"):
            self._patches()

    def test_moving_fe_off_sunday_without_new_proof_is_rejected(self):
        self.sources[0]["fields"]["due_date"] = "2020-03-02"
        with self.assertRaisesRegex(ValueError, "SOURCE_FACT_CHANGED"):
            self._patches()

    def test_conflict_keeps_known_preexisting_value_visible(self):
        fe_need = next(r for r in self.needs if r["symbol"] == "FE")
        fe_need["source_due"] = "2020-03-02"
        row, = [r for r in self._patches() if (r["case_id"], r["field"]) == (FE, "due_date")]
        self.assertEqual((row["old"], row["new"], row["status"]), ("2020-03-02", UNKNOWN, "CONFLICT"))

    def test_candidate_cannot_be_substituted_or_promoted(self):
        self.candidate[0]["ex_scope"] = "NYSE"
        with self.assertRaisesRegex(ValueError, "CANDIDATE_STATUS_CHANGED"):
            self._patches()

    def test_original_fe_stop_and_new_conditional_claim_coexist(self):
        rows = apply_strict_fe(self.strict, self._patches())
        by_model = {r["model"]: r for r in rows}
        self.assertEqual(by_model["H"]["nominal_receivable_usd"], Fraction("68.25"))
        self.assertEqual(by_model["M"]["nominal_receivable_usd"], Fraction("64.35"))
        self.assertEqual(by_model["B"]["nominal_receivable_usd"], 0)
        self.assertEqual(by_model["B"]["conditional_state"], "ZERO_RECORDED")
        self.assertTrue(all(r["cash_delta_from_terms_usd"] == 0 for r in rows))
        self.assertTrue(all(r["preserved_strict_status"] == "STOP" for r in rows))
        self.assertTrue(all(r["brokerage_credit"] == UNKNOWN for r in rows))

    def test_missing_quantity_and_missing_rate_remain_unknown(self):
        missing = deepcopy(self.strict)
        missing[0]["quantity_at_origin"] = UNKNOWN
        h = apply_strict_fe(missing, self._patches())[0]
        self.assertIsNone(h["nominal_receivable_usd"])
        self.assertEqual(h["saved_right_usd"], Fraction("68.25"))
        self.assertEqual(h["conditional_state"], UNKNOWN)
        partial = [r for r in self._patches() if (r["case_id"], r["field"]) != (FE, "rate_usd")]
        h = apply_strict_fe(self.strict, partial)[0]
        self.assertIsNone(h["nominal_receivable_usd"])
        self.assertEqual(h["saved_right_usd"], Fraction("68.25"))

    def test_patch_with_unrelated_evidence_or_new_value_is_not_applied(self):
        for field, value in (("evidence_id", "T_2020_Q3_10Q"), ("new", "2020-02-10")):
            with self.subTest(field=field):
                rows = self._patches()
                record = next(r for r in rows if (r["case_id"], r["field"]) == (FE, "record_date"))
                record[field] = value
                with self.assertRaisesRegex(ValueError, "(UNTRUSTED_PATCH_EVIDENCE|PATCH_VALUE_MISMATCH)"):
                    apply_strict_fe(self.strict, rows)

    def test_repeated_known_patch_cannot_enter_the_book_twice(self):
        patches = self._patches()
        with self.assertRaisesRegex(ValueError, "DUPLICATE_OR_INVALID_PATCH_FIELD"):
            apply_strict_fe(self.strict, patches + [patches[0]])
