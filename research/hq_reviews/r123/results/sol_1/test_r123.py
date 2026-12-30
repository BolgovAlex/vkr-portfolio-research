import csv
import json
import tempfile
import unittest
from copy import deepcopy
from fractions import Fraction
from pathlib import Path

from api import FINDING_FIELDS, SOURCE_FIELDS, apply_rights, build_findings
from run import BASE, CASE_HEADER, POSITION_HEADER, _read, calculate, verify_inputs, write_result


ROOT = Path(__file__).resolve().parents[5]


class ProofTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        shared = ROOT / BASE / "shared"
        cls.cases = _read(shared / "sol_1.csv", CASE_HEADER, 3)
        cls.positions = _read(shared / "sol_1_positions.csv", POSITION_HEADER, 8)
        cls.evidence = json.loads(Path(__file__).with_name("evidence.json").read_text(encoding="utf-8"))

    def build(self, cases=None, facts=None, sources=None):
        return build_findings(
            self.cases if cases is None else cases,
            self.evidence["facts"] if facts is None else facts,
            self.evidence["sources"] if sources is None else sources,
        )

    def test_exact_pay_does_not_confirm_exchange_ex_date(self):
        findings, links = self.build()
        self.assertEqual(len(findings), 3)
        self.assertEqual([row["refs"] for row in findings], ["sol_1-a", "sol_1-b", "sol_1-c"])
        self.assertTrue(all(row["match"] == "PAY" and row["ex"] == "UNKNOWN" for row in findings))
        self.assertTrue(all(row["pay_hint"] == row["documented_due"] for row in links))
        fields = {(r["issue"], r["date"]): (Fraction(r["rate"]), r["record"], r["due"]) for r in findings}
        self.assertEqual(fields, {
            ("274", "2019-05-31"): (Fraction("1.25"), "2019-06-03", "2019-06-17"),
            ("137", "2019-11-06"): (Fraction("0.93"), "2019-11-07", "2019-12-02"),
            ("274", "2019-11-27"): (Fraction("1.25"), "2019-11-29", "2019-12-16"),
        })

    def test_nee_rate_does_not_transfer_to_another_date(self):
        found, _ = self.build(facts=self.evidence["facts"][:2])
        self.assertEqual((found[0]["match"], found[0]["rate"]), ("PAY", "5/4"))
        self.assertEqual((found[2]["match"], found[2]["rate"], found[2]["due"]), ("UNKNOWN",) * 3)

    def test_wrong_pay_hint_outside_and_wrong_issuer_leave_local_gap(self):
        for case in (self.cases[0] | {"pay_hint": "2019-06-18"},
                     self.cases[0] | {"pay_hint": "OUTSIDE"},
                     self.cases[0] | {"anchor": "US.CIK0000065984.COMMON"}):
            with self.subTest(case=case):
                rows, _ = self.build(cases=[case, *self.cases[1:]])
                self.assertEqual((rows[0]["match"], rows[0]["rate"], rows[0]["due"]), ("UNKNOWN",) * 3)
                self.assertEqual((rows[1]["match"], rows[2]["match"]), ("PAY", "PAY"))
        found, _ = self.build(cases=[self.cases[0] | {"pay_hint": "OUTSIDE"}, *self.cases[1:]])
        self.assertEqual((found[0]["security_class"], found[0]["unit"]), ("COMMON", "USD_PER_COMMON_THEN"))

    def test_documented_ex_date_can_bind_without_pay_hint_and_conflict_stops_match(self):
        original, *rest = self.evidence["facts"]
        rows, _ = self.build(cases=[self.cases[0] | {"pay_hint": "OUTSIDE"}, *self.cases[1:]],
                             facts=[original | {"ex": "2019-05-31"}, *rest])
        self.assertEqual((rows[0]["match"], rows[0]["ex"]), ("EX", "2019-05-31"))
        rows, _ = self.build(facts=[original | {"ex": "2019-05-30"}, *rest])
        self.assertEqual((rows[0]["match"], rows[0]["rate"]), ("UNKNOWN", "UNKNOWN"))

    def test_pay_hint_shared_by_two_cases_of_one_issuer_is_ambiguous(self):
        extra = self.cases[0] | {"date": "2019-05-30"}
        rows, links = self.build(cases=[*self.cases, extra])
        self.assertEqual((rows[0]["match"], rows[0]["rate"], rows[0]["due"]), ("UNKNOWN",) * 3)
        self.assertIn("несколько модельных событий", links[0]["reason"])
        self.assertEqual((rows[1]["match"], rows[2]["match"]), ("PAY", "PAY"))

    def test_independent_fields_and_incompatible_events(self):
        original = self.evidence["facts"][0]
        sources = self.evidence["sources"] + [self.evidence["sources"][0] | {"ref": "sol_1-test"}]
        facts = self.evidence["facts"] + [original | {"ref": "sol_1-test", "rate": "1.20"}]
        rows, links = self.build(facts=facts, sources=sources)
        self.assertEqual((rows[0]["match"], rows[0]["rate"], rows[0]["due"]),
                         ("PAY", "UNKNOWN", "2019-06-17"))
        self.assertIn("rate", links[0]["reason"])
        ambiguous = self.evidence["facts"] + [original | {"ref": "sol_1-test", "declared": "2019-05-24"}]
        rows, _ = self.build(facts=ambiguous, sources=sources)
        self.assertEqual((rows[0]["match"], rows[0]["rate"], rows[0]["due"]), ("UNKNOWN",) * 3)

    def test_doc_window_duplicate_key_and_impossible_rate(self):
        past_window = [self.evidence["sources"][0] | {"document_date": "2021-01-02"}, *self.evidence["sources"][1:]]
        found, _ = self.build(sources=past_window)
        self.assertEqual(found[0]["match"], "UNKNOWN")
        for facts in (
            self.evidence["facts"] + [self.evidence["facts"][0]],
            [self.evidence["facts"][0] | {"rate": "-0.01"}, *self.evidence["facts"][1:]],
            [self.evidence["facts"][0] | {"rate": 1.25}, *self.evidence["facts"][1:]],
        ):
            with self.subTest(facts=facts), self.assertRaises(ValueError):
                self.build(facts=facts)

    def test_all_eight_amounts_and_no_cash_credit(self):
        findings, _ = self.build()
        before = deepcopy((self.cases, self.positions, findings))
        rows = apply_rights(self.cases, self.positions, findings)
        expected = {
            ("2019-05-31", "H"): "18.75", ("2019-05-31", "B"): "37.50", ("2019-05-31", "M"): "21.25",
            ("2019-11-06", "H"): "47.43", ("2019-11-06", "B"): "0.93", ("2019-11-06", "M"): "16.74",
            ("2019-11-27", "H"): "40", ("2019-11-27", "M"): "35",
        }
        self.assertEqual({(r["date"], r["model"]): r["accrued"] for r in rows},
                         {k: Fraction(v) for k, v in expected.items()})
        for row in rows:
            self.assertEqual((row["known_increment"], row["open_at_plan_due"]), (row["accrued"], row["accrued"]))
            self.assertIsNone(row["old_accrued"])
            self.assertIsNone(row["accrual_delta"])
            self.assertEqual((row["cash_credit"], row["actual_credit"]), (0, "UNKNOWN"))
        self.assertEqual((self.cases, self.positions, findings), before)

    def test_existing_rate_is_preserved_and_invalid_quantities_fail(self):
        findings, _ = self.build()
        cases = [self.cases[0] | {"rate": "1.00"}, *self.cases[1:]]
        row = apply_rights(cases, [self.positions[0]], findings)[0]
        self.assertEqual((row["old_accrued"], row["accrued"], row["accrual_delta"]), (15, 15, 0))
        for value in ("1.5", 1.5, True, "-1"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "positions"):
                apply_rights(self.cases, [self.positions[0] | {"prior": value}], findings)


class PublishedDataTests(unittest.TestCase):
    def test_nee_mark_change_flips_for_each_book(self):
        tables, result = calculate(ROOT)
        price = {row["model"]: row for row in tables[4]}
        expected = {"H": ("-10.95", "7.80"), "B": ("-21.90", "15.60"), "M": ("-12.41", "8.84")}
        for book, values in expected.items():
            row = price[book]
            self.assertEqual((row["price_change_usd"], row["change_with_right_usd"]), tuple(map(Fraction, values)))
            self.assertEqual((row["price_change_sign"], row["change_with_right_sign"]), ("NEGATIVE", "POSITIVE"))
            self.assertEqual(row["rate_per_post_split_share"], Fraction("0.3125"))
            self.assertLess(row["change_if_mixed_units_usd"], 0)
        self.assertEqual((result["cases"], result["positions"], result["known_amounts"]), (3, 8, 8))

    def test_csv_contract_and_missing_cash_status(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder)
            write_result(ROOT, output)
            for name, header, size in (("findings", FINDING_FIELDS, 3), ("sources", SOURCE_FIELDS, 5)):
                with (output / (name + ".csv")).open(newline="", encoding="utf-8") as file:
                    reader = csv.DictReader(file)
                    self.assertEqual(tuple(reader.fieldnames), header)
                    self.assertEqual(len(list(reader)), size)
            summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["limits"]["actual_credit"], "UNKNOWN")
            self.assertEqual(summary["limits"]["new_market_run"], "STOP")

    def test_partial_sources_allow_an_offline_chapter(self):
        from report import section
        from run import _price_effect

        shared = ROOT / BASE / "shared"
        cases = _read(shared / "sol_1.csv", CASE_HEADER, 3)
        positions = _read(shared / "sol_1_positions.csv", POSITION_HEADER, 8)
        evidence = json.loads(Path(__file__).with_name("evidence.json").read_text(encoding="utf-8"))
        sources = [r for r in evidence["sources"] if r["ref"] != "sol_1-b"]
        findings, links = build_findings(cases, evidence["facts"], sources)
        rights = apply_rights(cases, positions, findings)
        price = _price_effect(rights, evidence["price_example"])
        chapter = section((findings, sources, links, rights, price),
                          dict(matched_cases=2, known_amounts=5))
        self.assertIn("восстановлено для 5 строк", chapter)
        self.assertTrue(all(r["accrued"] is None for r in rights if r["issue"] == "137"))

    def test_tampered_input_manifest_stops(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / BASE).mkdir(parents=True)
            (root / BASE / "sol_1.sha256").write_text("different manifest\n")
            with self.assertRaisesRegex(ValueError, "STOP: опись"):
                verify_inputs(root)


if __name__ == "__main__":
    unittest.main()
