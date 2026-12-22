"""Только синтетические цены, условия и подтверждения для R27 Terra A."""

import csv
import hashlib
import importlib.util
import io
import unittest
from fractions import Fraction
from pathlib import Path


spec = importlib.util.spec_from_file_location("r27_conditional", Path(__file__).with_name("conditional.py"))
conditional = importlib.util.module_from_spec(spec)
spec.loader.exec_module(conditional)


def price(**changes):
    row = dict(signal="2020-09-30", date="2020-10-08", security_id="CUSIP.00206R102",
               source_rows="1", source_status="conditional_nominal_vendor_close",
               source_close_usd="31.75", share_factor_from_anchor="1.0",
               cash_failure="true", basis_failure="false", unit="USD",
               unit_evidence="synthetic", admissible="UNKNOWN", admissible_close_usd="",
               reason="CASH_FAILURE")
    row.update(changes)
    return row


def condition(**changes):
    row = dict(signal="2020-09-30", date="2020-10-08", security_id="CUSIP.00206R102",
               symbol="T", price="UNKNOWN", event="STOP", possible_stock="0",
               cause="CASH_FAILURE", date_status="UNKNOWN_CONFLICT", candidate_usd="0.13",
               planned="2020-11-02", alternative="2020-10-09", source_action="STOP")
    row.update(changes)
    return row


def encode(rows):
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode("utf-8")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def book(prices=None, conditions=None):
    prices = prices if prices is not None else [price()]
    conditions = conditions if conditions is not None else [condition()]
    price_bytes, condition_bytes = encode(prices), encode(conditions)
    item = conditional.ConditionalBook(price_bytes, sha(price_bytes), condition_bytes, sha(condition_bytes))
    return item, price_bytes, condition_bytes


def proof(p, c, price_bytes, condition_bytes):
    return dict(signal=p["signal"], date=p["date"], security_id=p["security_id"],
                price_file_sha256=sha(price_bytes), conditions_file_sha256=sha(condition_bytes),
                price_row_sha256=conditional.row_digest(p), conditions_row_sha256=conditional.row_digest(c),
                source_close_usd=p["source_close_usd"], event_date=c["date"],
                event_amount_usd=c["candidate_usd"], event_unit="USD/share",
                planned_date=c["planned"], status="CONFIRMED", evidence_id="synthetic-proof-1")


def assess(item, p, evidence=None, trusted=()):
    return item.assess(p["signal"], p["date"], p["security_id"],
                       proof=evidence, trusted_proof_sha256=trusted)


def synthetic_cases():
    """Воспроизводимые строки для отчета, все значения и proof искусственные."""
    p, c = price(), condition()
    item, raw_p, raw_c = book([p], [c])
    confirmation = proof(p, c, raw_p, raw_c)
    trusted = (conditional.proof_digest(confirmation),)
    results = []

    def add(case, row, outcome, expected_status, expected_candidate=""):
        candidate = outcome["conditional_candidate_usd"]
        candidate_text = "" if candidate is None else str(candidate)
        if (outcome["base_status"] != "UNKNOWN" or outcome["conditional_status"] != expected_status
                or candidate_text != expected_candidate):
            raise AssertionError((case, outcome, expected_status, expected_candidate))
        results.append(dict(case=case, origin="SYNTHETIC", signal=row["signal"], date=row["date"],
                            security_id=row["security_id"], base_status=outcome["base_status"],
                            status=outcome["conditional_status"], candidate=candidate_text,
                            expected=expected_status, expected_candidate=expected_candidate,
                            reason=outcome["reason"], check="PASS"))

    add("trusted_condition", p, assess(item, p, confirmation, trusted), "CONDITIONAL_ONLY", "127/4")
    altered_date = dict(confirmation, event_date="2020-10-09")
    add("t_date_substitution", p, assess(item, p, altered_date,
                                         (conditional.proof_digest(altered_date),)), "UNKNOWN")
    neighbor = price(date="2020-10-07", source_close_usd="29.25")
    neighbor_book, neighbor_price, neighbor_condition = book([p, neighbor], [c])
    altered_price = proof(p, c, neighbor_price, neighbor_condition)
    altered_price["price_row_sha256"] = conditional.row_digest(neighbor)
    altered_price["source_close_usd"] = neighbor["source_close_usd"]
    add("neighbor_price_substitution", p, assess(neighbor_book, p, altered_price,
                                                 (conditional.proof_digest(altered_price),)), "UNKNOWN")
    altered_amount = dict(confirmation, event_amount_usd="0.14")
    add("cash_amount_substitution", p, assess(item, p, altered_amount,
                                               (conditional.proof_digest(altered_amount),)), "UNKNOWN")
    add("untrusted_proof", p, assess(item, p, confirmation), "UNKNOWN")
    pfe_key = dict(signal="2020-10-30", date="2020-11-17", security_id="CUSIP.717081103")
    pfe_price = price(**pfe_key, basis_failure="true", reason="CASH_FAILURE;BASIS_FAILURE")
    pfe_condition = condition(**pfe_key, symbol="PFE")
    pfe_book, pfe_raw_price, pfe_raw_condition = book([pfe_price], [pfe_condition])
    pfe_proof = proof(pfe_price, pfe_condition, pfe_raw_price, pfe_raw_condition)
    add("pfe_basis_break", pfe_price, assess(pfe_book, pfe_price, pfe_proof,
                                              (conditional.proof_digest(pfe_proof),)), "UNKNOWN")
    return results


class ConditionalTests(unittest.TestCase):
    def setUp(self):
        self.p, self.c = price(), condition()
        self.item, self.raw_p, self.raw_c = book([self.p], [self.c])
        self.proof = proof(self.p, self.c, self.raw_p, self.raw_c)
        self.trust = (conditional.proof_digest(self.proof),)

    def assert_unknown(self, result):
        self.assertEqual(result["base_status"], "UNKNOWN")
        self.assertEqual(result["conditional_status"], "UNKNOWN")
        self.assertIsNone(result["conditional_candidate_usd"])

    def test_synthetic_confirmation_returns_only_separate_raw_price(self):
        result = assess(self.item, self.p, self.proof, self.trust)
        self.assertEqual(result["base_status"], "UNKNOWN")
        self.assertEqual(result["conditional_status"], "CONDITIONAL_ONLY")
        self.assertEqual(result["conditional_candidate_usd"], Fraction("31.75"))
        self.assertNotEqual(result["conditional_candidate_usd"], Fraction("0.13"))
        self.assertNotIn("value_usd", result)
        self.assertNotIn("archived_fill", result)

    def test_absence_or_self_derived_proof_is_not_external_trust(self):
        self.assert_unknown(assess(self.item, self.p))
        self.assert_unknown(assess(self.item, self.p, self.proof))
        self.assert_unknown(assess(self.item, self.p, self.proof, ("a" * 64,)))
        with self.assertRaises(conditional.Stop):
            assess(self.item, self.p, self.proof, self.trust[0])

    def test_wrong_date_amount_price_source_or_unit_even_with_new_digest(self):
        for field, value in (("date", "2020-10-09"), ("event_date", "2020-10-09"),
                             ("event_amount_usd", "0.14"), ("source_close_usd", "31.76"),
                             ("price_file_sha256", "a" * 64), ("conditions_file_sha256", "b" * 64),
                             ("price_row_sha256", "c" * 64), ("conditions_row_sha256", "d" * 64),
                             ("event_unit", "USD"), ("planned_date", "2020-11-03"),
                             ("security_id", "CUSIP.58933Y105"), ("status", "CANDIDATE")):
            altered = dict(self.proof, **{field: value})
            with self.subTest(field=field):
                self.assert_unknown(assess(self.item, self.p, altered, self.trust))
                # Даже отдельно доверенный digest ошибочной записи не меняет исходные строки
                self.assert_unknown(assess(self.item, self.p, altered, (conditional.proof_digest(altered),)))

    def test_neighbor_price_cannot_be_substituted(self):
        neighbor = price(date="2020-10-07", source_close_usd="29.25")
        item, raw_p, raw_c = book([self.p, neighbor], [self.c])
        wrong = proof(self.p, self.c, raw_p, raw_c)
        wrong["price_row_sha256"] = conditional.row_digest(neighbor)
        wrong["source_close_usd"] = neighbor["source_close_usd"]
        self.assert_unknown(assess(item, self.p, wrong, (conditional.proof_digest(wrong),)))

    def test_changed_source_file_and_changed_condition_do_not_reuse_proof(self):
        changed_price = encode([price(source_close_usd="31.76")])
        with self.assertRaisesRegex(conditional.Stop, "price SHA mismatch"):
            conditional.ConditionalBook(changed_price, sha(self.raw_p), self.raw_c, sha(self.raw_c))
        changed_c = condition(candidate_usd="0.14")
        item, _, _ = book([self.p], [changed_c])
        self.assert_unknown(assess(item, self.p, self.proof, self.trust))

    def test_sha_checked_for_both_files_before_any_csv_parsing(self):
        invalid_csv = b"not,a,valid,header\n"
        with self.assertRaisesRegex(conditional.Stop, "conditions SHA mismatch"):
            conditional.ConditionalBook(invalid_csv, sha(invalid_csv), self.raw_c, "0" * 64)

    def test_pfe_basis_failure_and_unresolved_source_never_admit_cash(self):
        key = dict(signal="2020-10-30", date="2020-11-17", security_id="CUSIP.717081103")
        p = price(**key, basis_failure="true", reason="CASH_FAILURE;BASIS_FAILURE")
        c = condition(**key, symbol="PFE")
        item, raw_p, raw_c = book([p], [c])
        evidence = proof(p, c, raw_p, raw_c)
        result = assess(item, p, evidence, (conditional.proof_digest(evidence),))
        self.assert_unknown(result)
        self.assertEqual(result["reason"], "UNRESOLVED_PRICE_BASIS")
        p = price(**key, basis_failure="false", source_status="unresolved_price_basis")
        item, raw_p, raw_c = book([p], [c])
        evidence = proof(p, c, raw_p, raw_c)
        self.assert_unknown(assess(item, p, evidence, (conditional.proof_digest(evidence),)))

    def test_duplicate_keys_or_missing_fields_are_stop(self):
        duplicated = encode([self.p, self.p])
        with self.assertRaisesRegex(conditional.Stop, "duplicate key"):
            conditional.ConditionalBook(duplicated, sha(duplicated), self.raw_c, sha(self.raw_c))
        duplicated_conditions = encode([self.c, self.c])
        with self.assertRaisesRegex(conditional.Stop, "duplicate key"):
            conditional.ConditionalBook(self.raw_p, sha(self.raw_p), duplicated_conditions, sha(duplicated_conditions))
        missing = dict(self.p)
        del missing["basis_failure"]
        raw_missing = encode([missing])
        with self.assertRaisesRegex(conditional.Stop, "missing or duplicate headers"):
            conditional.ConditionalBook(raw_missing, sha(raw_missing), self.raw_c, sha(self.raw_c))

    def test_invalid_source_flags_currency_price_and_condition_stop(self):
        for changes in ({"source_status": "adjusted"}, {"unit": "EUR"},
                        {"cash_failure": "false"}, {"source_rows": "2"},
                        {"share_factor_from_anchor": "2"}, {"source_close_usd": "0"},
                        {"source_close_usd": "NaN"}, {"admissible_close_usd": "31.75"},
                        {"reason": ""}):
            p = price(**changes)
            item, _, _ = book([p], [self.c])
            with self.subTest(changes=changes), self.assertRaises(conditional.Stop):
                assess(item, p)
        for changes in ({"candidate_usd": "0"}, {"cause": ""}, {"symbol": "MRK"},
                        {"event": "OK"}, {"planned": ""}, {"date_status": ""}):
            item, _, _ = book([self.p], [condition(**changes)])
            with self.subTest(changes=changes), self.assertRaises(conditional.Stop):
                assess(item, self.p)

    def test_key_missing_invalid_proof_and_outside_scope_do_not_admit(self):
        absent = dict(self.p, date="2020-10-09")
        self.assert_unknown(assess(self.item, absent, self.proof, self.trust))
        incomplete = dict(self.proof)
        del incomplete["event_amount_usd"]
        self.assert_unknown(assess(self.item, self.p, incomplete, self.trust))
        with self.assertRaises(conditional.Stop):
            self.item.assess("2020-09-30", "not-a-date", self.p["security_id"])
        p = price(signal="2020-03-31", date="2020-04-08")
        c = condition(signal=p["signal"], date=p["date"])
        item, raw_p, raw_c = book([p], [c])
        evidence = proof(p, c, raw_p, raw_c)
        result = assess(item, p, evidence, (conditional.proof_digest(evidence),))
        self.assert_unknown(result)
        self.assertEqual(result["reason"], "NO_CONDITIONAL_RULE")

    def test_mrk_both_dates_and_late_planned_date_are_conditional_only(self):
        for signal, day, planned in (("2020-05-29", "2020-06-12", "2020-07-07"),
                                     ("2020-11-30", "2020-12-14", "2021-01-08")):
            p = price(signal=signal, date=day, security_id="CUSIP.58933Y105")
            c = condition(signal=signal, date=day, security_id="CUSIP.58933Y105",
                          symbol="MRK", planned=planned, alternative="", date_status="SOURCE_REPORTED_EXPLICIT")
            item, raw_p, raw_c = book([p], [c])
            evidence = proof(p, c, raw_p, raw_c)
            result = assess(item, p, evidence, (conditional.proof_digest(evidence),))
            self.assertEqual(result["base_status"], "UNKNOWN")
            self.assertEqual(result["conditional_status"], "CONDITIONAL_ONLY")
            self.assertEqual(result["conditional_candidate_usd"], Fraction("31.75"))

    def test_synthetic_cases_for_output_are_checked(self):
        rows = synthetic_cases()
        self.assertEqual(len(rows), 6)
        self.assertEqual({row["check"] for row in rows}, {"PASS"})
        self.assertEqual({row["origin"] for row in rows}, {"SYNTHETIC"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
