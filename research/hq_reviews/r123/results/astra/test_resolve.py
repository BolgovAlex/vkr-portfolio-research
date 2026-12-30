"""Проверки на предоставленных строках и на изолированных копиях известных событий"""

import importlib.util
import unittest
from copy import deepcopy
from fractions import Fraction
from pathlib import Path


SPEC = importlib.util.spec_from_file_location("run_astra", Path(__file__).with_name("run.py"))
if not SPEC or not SPEC.loader:
    raise ImportError("run")
run = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(run)
api, U = run.api, run.U
CASES, CLAIMS = run.inputs(Path(__file__).resolve().parents[5])
ETR, T = [r for r in CASES if r["assignment"] == "control"]


def masked(case):
    return dict(case, rate=U, due=U)


class Resolve(unittest.TestCase):
    def setUp(self):
        self.case = masked(ETR)
        self.offer, self.source = run.training(ETR)
        self.args = ([self.case], [self.offer], [self.source])

    def single(self, **edits):
        return api.resolve([self.case], [dict(self.offer, **edits)], [self.source])[0]

    def blocked(self, row, reason):
        self.assertEqual(row["reason"], reason)
        self.assertEqual([row[k] for k in ("rate", "due", "match", "refs")], [U] * 4)

    def test_exact_contract_order_no_mutation(self):
        before = deepcopy(self.args)
        row, = api.resolve(*self.args)
        self.assertEqual(self.args, before)
        self.assertEqual(list(row), "issue date rate due match refs reason".split())
        self.assertTrue(all(isinstance(x, str) for x in row.values()))
        self.assertEqual((row["rate"], row["due"], row["match"]), ("91/100", "2019-03-01", "EX"))
        self.assertTrue(row["reason"].startswith("CONTROL_ONLY|"))
        self.assertEqual(api.resolve([], [], []), [])

    def test_independent_fields_without_overwriting(self):
        self.assertEqual(self.single(due=U)["rate"], ETR["rate"])
        self.assertEqual(self.single(rate=U)["due"], ETR["due"])
        self.assertEqual(self.single(due=U)["due"], U)
        self.assertEqual(self.single(rate=U)["rate"], U)
        self.case["rate"] = "0.91"
        self.assertEqual(self.single()["rate"], "0.91")
        self.assertNotIn("CONFLICT", self.single()["reason"])
        row = self.single(rate="1")
        self.assertEqual((row["rate"], row["due"]), ("0.91", ETR["due"]))
        self.assertIn("RATE_CONFLICT_KEPT", row["reason"])
        self.case["due"] = ETR["due"]
        for result in (self.single(scope=U), api.resolve([self.case], [], [])[0]):
            self.assertEqual((result["rate"], result["due"]), ("0.91", ETR["due"]))
            self.assertEqual(result["match"], U)

    def test_identity_link_scope(self):
        for field, value, reason in [
            ("anchor", T["anchor"], "ANCHOR"), ("anchor", U, "ANCHOR"), ("issuer", U, "ISSUER"),
            ("issuer", "ETR", "ISSUER"), ("scope", "CURRENT", "SCOPE"),
            ("security_class", "PREFERRED", "CLASS"), ("unit", "USD_ADJUSTED", "UNIT"),
            ("ex", ETR["signal"], "EX_CONFLICT"), ("ex", U, "EX_CONFLICT"),
            ("match", U, "NO_LINK"), ("due", "OUTSIDE", "DUE_CONFLICT"),
            ("record", "2019-03-04", "DUE_CONFLICT"), ("due", "2019-12-02", "HINT_CONFLICT"),
            ("record", "2019-02-29", "RECORD_CONFLICT"),
        ]:
            with self.subTest(field=field, value=value):
                self.blocked(self.single(**{field: value}), reason)
        self.blocked(self.single(ex=U, record="2019-02-14"), "EX_CONFLICT")

    def test_pay_with_unique_date_only(self):
        self.offer, self.source = run.training(ETR, "PAY")
        row = self.single()
        self.assertEqual(row["match"], "PAY")
        self.assertIn("CONDITIONAL_PAY", row["reason"])
        self.blocked(self.single(ex=ETR["date"]), "PAY_WITH_EX")
        self.blocked(self.single(due=U), "PAY_NO_EXACT_DAY")
        self.blocked(self.single(due="2019-12-02"), "PAY_NO_EXACT_DAY")
        same_hint = dict(self.case, date="2019-11-06")
        collision = api.resolve([self.case, same_hint], [self.offer], [self.source])
        self.blocked(collision[0], "PAY_AMBIGUOUS")
        self.case["pay_hint"] = "OUTSIDE"
        self.blocked(self.single(), "PAY_NO_EXACT_DAY")
        self.blocked(self.single(due="OUTSIDE"), "PAY_NO_EXACT_DAY")
        self.offer, self.source = run.training(ETR, "EX")
        self.assertEqual(self.single(due=U)["rate"], "91/100")
        self.assertEqual(self.single(due=U)["due"], U)

    def test_document_metadata_and_references(self):
        ref = self.source["ref"]
        for edits, reason in [
            (dict(refs=U), "NO_REFS"), (dict(refs="control-missing"), "UNLISTED_REF"),
            (dict(refs=ref + "|control-missing"), "UNLISTED_REF"),
            (dict(refs=ref + "|" + ref), "REF_LIST"), (dict(refs="sol_4-x"), "REF_ROLE")]:
            self.blocked(self.single(**edits), reason)
        for field, value, reason in [
            ("fact", "", "DOCUMENT_FIELDS"), ("locator", U, "DOCUMENT_FIELDS"),
            ("url", U, "CONTROL_ONLY"), ("sha256", "abc", "DOCUMENT_HASH"),
            ("document_date", "2017-12-31", "DOCUMENT_WINDOW"),
            ("document_date", "2021-01-01", "DOCUMENT_WINDOW"),
            ("document_date", "2019-02-30", "DOCUMENT_WINDOW")]:
            with self.subTest(field=field):
                source = dict(self.source, **{field: value})
                self.blocked(api.resolve([self.case], [self.offer], [source])[0], reason)
        for day in ("2018-01-01", "2020-12-31"):
            source = dict(self.source, document_date=day, sha256="a" * 64)
            self.assertEqual(api.resolve([self.case], [self.offer], [source])[0]["match"], "EX")
        self.case = masked(T)
        self.offer, self.source = run.training(T)
        self.source["document_date"] = "2020-12-31"
        self.blocked(self.single(), "DOCUMENT_WINDOW")
        self.source["document_date"] = "2021-12-31"
        self.assertEqual(self.single()["match"], "EX")

    def test_incomplete_evidence_does_not_spread(self):
        findings, sources = zip(run.training(T), run.training(ETR))
        cases = [masked(ETR), masked(T)]
        rows = api.resolve(cases, list(findings), [sources[0]])
        self.blocked(rows[0], "UNLISTED_REF")
        self.assertEqual(rows[1]["rate"], "13/25")
        self.assertEqual([run.key(r) for r in rows], [run.key(c) for c in cases])
        self.blocked(api.resolve([masked(T)], [self.offer], [self.source])[0], "NO_FINDING")

    def test_no_control_in_production(self):
        actual = next(c for c in CASES if c["date"] == "2019-11-06")
        self.assertEqual(ETR["anchor"], actual["anchor"])
        self.blocked(api.resolve([actual], [self.offer], [self.source])[0], "NO_FINDING")
        altered = dict(self.offer, date=actual["date"], ex=actual["date"], due=U)
        self.blocked(api.resolve([actual], [altered], [self.source])[0], "CONTROL_ONLY")
        altered.update(issuer="Проверка изоляции", refs="sol_1-check")
        copy = dict(self.source, ref=altered["refs"])
        for url in (copy["url"], U, "https://r123.invalid/test", "file:///test"):
            self.blocked(api.resolve([actual], [altered], [dict(copy, url=url)])[0], "DOCUMENT_URL")
        with self.assertRaisesRegex(ValueError, "control"):
            run.training(actual)

    def test_link_syntax_without_reading_content(self):
        # Проверяется только форма адреса, путь задания не служит доказательством
        url = f"https://github.com/BolgovAlex/vkr-portfolio-research/blob/{run.BASE}/{run.FOLDER}/CONTRACT.md"
        self.assertTrue(api._direct(url))
        for bad in (U, "https://issuer.example.com/terms", "https://issuer.invalid/terms",
                    "https://github.com/search?q=terms", "file:///test"):
            self.assertFalse(api._direct(bad))

    def test_ambiguity_by_pay_does_not_remove_direct_ex(self):
        sibling = dict(self.case, date="2019-11-06")
        direct, other = api.resolve([self.case, sibling], [self.offer], [self.source])
        self.assertEqual(direct["match"], "EX")
        self.blocked(other, "NO_FINDING")

    def test_bad_keys_or_numbers(self):
        for i, name in enumerate(("cases", "findings", "sources")):
            args = deepcopy(self.args)
            args[i].append(args[i][0])
            with self.assertRaisesRegex(ValueError, name):
                api.resolve(*args)
        for rate in ("1/0", "-1", "nan", "0,91", "1.1.1", "1e2", None, 1):
            with self.subTest(rate=rate), self.assertRaisesRegex(ValueError, "findings"):
                self.single(rate=rate)
        with self.assertRaisesRegex(ValueError, "cases"):
            api.resolve([dict(self.case, rate="-1/4")], [], [])
        with self.assertRaisesRegex(ValueError, "findings"):
            self.single(date="2019-02-29")


class Application(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables = run.calculate(CASES, CLAIMS)

    def test_all_claims_preserved(self):
        source = deepcopy(CLAIMS)
        baseline = api.resolve(CASES, [], [])
        self.assertEqual(run.apply(source, baseline), CLAIMS)
        self.assertEqual(source, CLAIMS)
        self.assertEqual(len(source), 343)
        self.assertEqual(len(self.tables["resolved"]), 9)
        self.assertEqual(len(self.tables["archive_effect"]), 19)
        self.assertEqual(sum(r["amount"] == U for r in source), 22)
        for r in self.tables["archive_effect"]:
            self.assertEqual((r["new_due"], r["new_rate"], r["new_amount"]), (U, U, U))
            self.assertEqual(r["amount_difference_usd"], U)
        self.assertTrue(all(r["date"] != "2020-10-08" for r in self.tables["resolved"]))

    def test_books_and_partial_proof(self):
        expected = {("137", "B"): (116, "105.56"), ("3", "B"): (191, "99.32"), ("3", "M"): (43, "22.36")}
        rows = self.tables["control_effect"]
        self.assertEqual(len(rows), 21)
        for r in rows:
            prior, dollars = expected[r["issue"], r["model"]]
            self.assertEqual(int(r["prior"]), prior)
            self.assertEqual(r["scope"], "CONTROL_ONLY")
            if r["scenario"] in ("ONLY_DUE", "NO_FACTS"):
                self.assertEqual(r["new_amount"], U)
            else:
                self.assertEqual(Fraction(r["new_amount"]), Fraction(dollars))
            if r["scenario"] in ("ONLY_RATE", "NO_FACTS"):
                self.assertEqual(r["new_due"], U)
            else:
                self.assertEqual(r["new_due"], ETR["due"] if r["issue"] == "137" else T["due"])
            if r["scenario"] == "DUE":
                self.assertEqual(r["amount_difference_usd"], "0")
            else:
                self.assertEqual(r["amount_difference_usd"], U)

    def test_same_planned_day_separate_issues(self):
        rows = {(r["scenario"], r["issue"], r["model"]): r for r in self.tables["control_due"]}
        m = rows["ONLY_RATE", "3", "M"]
        self.assertEqual(m["other_issues"], "383")
        self.assertEqual(Fraction(m["new_known_dated_usd"]), Fraction("76.555"))
        self.assertEqual(m["new_full_dated_usd"], U)
        self.assertEqual(rows["ONLY_DUE", "3", "M"]["new_full_dated_usd"], U)
        self.assertEqual(Fraction(rows["BOTH", "3", "M"]["new_full_dated_usd"]), Fraction("98.915"))
        self.assertEqual(Fraction(rows["BOTH", "137", "B"]["new_full_dated_usd"]), Fraction("191.8475"))
        self.assertTrue(all(r["cash_receipt"] == U for r in rows.values()))

    def test_reject_controls_and_invalid_claim(self):
        self.assertEqual(len(self.tables["rejected"]), 5)
        for r in self.tables["rejected"]:
            self.assertEqual((r["rate"], r["due"], r["match"]), (U, U, U))
        with self.assertRaisesRegex(ValueError, "claims"):
            run.apply([CLAIMS[0], CLAIMS[0]], [])
        for bad in (dict(prior="1/2"), dict(amount="1")):
            with self.assertRaisesRegex(ValueError, "claims"):
                run.apply([dict(CLAIMS[0], **bad)], [])


if __name__ == "__main__":
    unittest.main()
