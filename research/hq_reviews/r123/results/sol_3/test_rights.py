"""Авторские проверки допуска, точных начислений и запрета зачисления"""

import json
import unittest
from copy import deepcopy
from fractions import Fraction
from pathlib import Path

from rights import (
    FINDING_FIELDS, SOURCE_FIELDS, UNKNOWN, claims, compare_two_events, entitlement_calendar, findings,
)
from run import read_csv, summarize


HERE = Path(__file__).resolve().parent
SHARED = HERE.parents[1] / "shared"


class RightsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = read_csv(SHARED / "sol_3.csv")
        cls.positions = read_csv(SHARED / "sol_3_positions.csv")
        cls.docs = json.loads((HERE / "evidence.json").read_text(encoding="utf-8"))
        cls.changes = findings(cls.cases, cls.docs)
        cls.rights = claims(cls.cases, cls.positions, cls.changes)
        cls.timeline = entitlement_calendar(cls.rights)

    def test_findings_schema_and_all_exact_terms(self):
        actual = []
        for row in self.changes:
            self.assertEqual(tuple(row), FINDING_FIELDS)
            self.assertEqual(row["scope"], "RETROSPECTIVE")
            self.assertEqual((row["security_class"], row["unit"]), ("COMMON", "USD_PER_COMMON_THEN"))
            actual.append((row["issue"], row["date"], row["match"], row["ex"], row["record"],
                           Fraction(row["rate"]), row["due"], row["refs"]))
        self.assertEqual(actual, [
            ("319", "2021-04-30", "EX", "2021-04-30", "2021-05-03",
             Fraction("0.235"), "2021-05-14", "sol_3-a"),
            ("319", "2021-05-28", "EX", "2021-05-28", "2021-06-01",
             Fraction("0.235"), "2021-06-15", "sol_3-b"),
            ("3", "2021-10-07", "PAY", UNKNOWN, "2021-10-11",
             Fraction("0.52"), "2021-11-01", "sol_3-c"),
        ])
        for doc in self.docs:
            self.assertTrue(all(doc[field] for field in SOURCE_FIELDS))
            self.assertRegex(doc["sha256"], r"^[0-9a-f]{64}$")

    def test_preferred_terms_with_same_due_are_never_applied(self):
        doc = deepcopy(self.docs[2])
        excluded = doc["terms"][1:]
        self.assertEqual([(term["rate"], term["depositary_rate"]) for term in excluded],
                         [("312.50", "0.3125"), ("296.875", "0.296875")])
        self.assertTrue(all(term["due"] == "2021-11-01" for term in excluded))
        doc["terms"] = excluded
        unresolved, = findings([self.cases[2]], [doc])
        self.assertEqual((unresolved["match"], unresolved["rate"], unresolved["due"]),
                         (UNKNOWN, UNKNOWN, UNKNOWN))

    def test_pay_needs_exact_hint_and_no_conflicting_explicit_ex(self):
        case, doc = self.cases[2], self.docs[2]
        for hint in ("2021-11-02", "OUTSIDE", UNKNOWN):
            with self.subTest(hint=hint):
                row, = findings([dict(case, pay_hint=hint)], [doc])
                self.assertEqual((row["match"], row["ex"], row["record"], row["rate"], row["due"]),
                                 (UNKNOWN, UNKNOWN, UNKNOWN, UNKNOWN, UNKNOWN))
        conflicting = deepcopy(doc)
        conflicting["terms"][0]["ex"] = "2021-10-08"
        row, = findings([case], [conflicting])
        self.assertEqual((row["match"], row["rate"]), (UNKNOWN, UNKNOWN))

    def test_pay_needs_unique_case_and_event(self):
        case, doc = self.cases[2], self.docs[2]
        ambiguous_rows = findings([case, dict(case, issue="313")], [doc])
        self.assertTrue(all(row["match"] == UNKNOWN for row in ambiguous_rows))
        second_doc = dict(doc, ref="sol_3-other-event")
        row, = findings([case], [doc, second_doc])
        self.assertEqual((row["match"], row["rate"], row["due"]), (UNKNOWN, UNKNOWN, UNKNOWN))

    def test_conflicting_rate_preserves_independent_terms(self):
        doc = deepcopy(self.docs[0])
        doc["ref"] = "sol_3-conflict-test"
        doc["terms"][0]["rate"] = "0.236"
        case = self.cases[0]
        change, = findings([case], [self.docs[0], doc])
        self.assertEqual((change["match"], change["rate"], change["due"]),
                         ("EX", UNKNOWN, "2021-05-14"))
        position = next(row for row in self.positions if row["date"] == case["date"])
        claim, = claims([case], [position], [change])
        self.assertEqual((claim["amount_usd"], claim["known_usd"], claim["due"]),
                         (UNKNOWN, "0", "2021-05-14"))

    def test_exact_book_claims_and_no_fake_old_amount(self):
        expected = {
            ("H", "2021-04-30"): "38.07", ("H", "2021-05-28"): "36.19", ("H", "2021-10-07"): "51.48",
            ("B", "2021-04-30"): "21.385", ("B", "2021-10-07"): "187.20",
            ("M", "2021-04-30"): "37.835", ("M", "2021-05-28"): "35.955", ("M", "2021-10-07"): "54.60",
        }
        self.assertEqual(len(self.rights), 8)
        for row in self.rights:
            self.assertEqual(Fraction(row["amount_usd"]), Fraction(expected[row["model"], row["date"]]))
            self.assertEqual(row["amount_usd"], row["known_gain_usd"])
            self.assertEqual((row["old_amount_usd"], row["full_change_usd"]), (UNKNOWN, UNKNOWN))
            self.assertEqual((row["old_known_usd"], row["cash_credit_usd"]), ("0", "0"))

    def test_due_checkpoints_do_not_settle(self):
        due = [row for row in self.timeline if row["checkpoint"] == "PLANNED_DATE"]
        self.assertEqual(len(due), 8)
        self.assertEqual({row["due"] for row in due}, {"2021-05-14", "2021-06-15", "2021-11-01"})
        self.assertTrue(all(row["as_of"] == row["due"] and row["term_status"] == "DUE_PLAN_ONLY"
                            for row in due))
        self.assertTrue(all((row["actual_receipt"], row["spendable"], row["cash_credit_usd"])
                            == (UNKNOWN, UNKNOWN, "0") for row in self.timeline))
        self.assertEqual(len(due), len(self.timeline) - len(due))

    def test_realty_decomposition_and_book_totals(self):
        comparisons = compare_two_events(self.rights, "319")
        self.assertEqual([row["model"] for row in comparisons], ["H", "M"])
        for row in comparisons:
            self.assertEqual(row["second_prior"] - row["first_prior"], -8)
            self.assertEqual(Fraction(row["quantity_effect_usd"]), Fraction("-1.88"))
            self.assertEqual(Fraction(row["rate_effect_usd"]), 0)
            self.assertEqual(Fraction(row["total_change_usd"]),
                             Fraction(row["second_right_usd"]) - Fraction(row["first_right_usd"]))
        results = summarize(self.changes, self.rights, self.timeline, comparisons)
        self.assertEqual({row["model"]: Fraction(row["total_rights_usd"]) for row in results["books"]},
                         {"B": Fraction("208.585"), "H": Fraction("125.74"), "M": Fraction("128.39")})
        self.assertEqual((results["trading"], results["further_lookup_T_2020"]), ("STOP", "STOP"))

    def test_reject_duplicate_negative_and_out_of_scope_inputs(self):
        with self.assertRaisesRegex(ValueError, "cases: DUPLICATE_KEY"):
            findings([self.cases[0]] * 2, self.docs)
        with self.assertRaisesRegex(ValueError, "sources: OUT_OF_SCOPE"):
            findings(self.cases, [dict(self.docs[0], document_date="2022-01-01")])
        with self.assertRaisesRegex(ValueError, "positions: INVALID_PRIOR"):
            claims(self.cases, [dict(self.positions[0], prior="-1")], self.changes)
        with self.assertRaisesRegex(ValueError, "positions: DUPLICATE_KEY"):
            claims(self.cases, self.positions + self.positions[:1], self.changes)

    def test_pure_partial_replay(self):
        cases, positions, docs = deepcopy((self.cases, self.positions, self.docs[:2]))
        before = deepcopy((cases, positions, docs))
        changes = findings(cases, docs)
        received = claims(cases, positions, changes)
        self.assertEqual((cases, positions, docs), before)
        self.assertEqual(sum(row["amount_usd"] == UNKNOWN for row in received), 3)
        self.assertEqual(len(entitlement_calendar(received)), 13)
