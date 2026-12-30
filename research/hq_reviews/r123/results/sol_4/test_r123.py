import csv
import sys
import unittest
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run import ANCHOR, CYCLE, FINDING_FIELDS, SOURCE_FIELDS, UNKNOWN, apply, checkpoints, findings, run

ROOT = Path(__file__).resolve().parents[5]


def event(day="2019-06-14", hint="2019-07-15", **changes):
    return {
        "issue": "107", "date": day, "symbol": "DTE", "anchor": ANCHOR, "assignment": "sol_4",
        "pay_hint": hint, "rate": UNKNOWN, "due": UNKNOWN,
    } | changes


def evidence(day="2019-06-14", **changes):
    return {
        "issue": "107", "date": day, "anchor": ANCHOR, "ref": "sol_4-test",
        "issuer": "DTE Energy Company", "security_class": "COMMON", "unit": "USD_PER_COMMON_THEN",
        "ex": UNKNOWN, "record": "2019-06-17", "rate": "0.9450", "due": "2019-07-15",
    } | changes


def source(ref="sol_4-test", **changes):
    return {
        "ref": ref, "document_date": "2019-05-09", "url": "https://example.com/test",
        "locator": "Искусственная строка", "fact": "Искусственный пример", "sha256": UNKNOWN,
    } | changes


def position(day="2019-06-14", prior="79"):
    return {"year": "2019", "model": "B", "issue": "107", "date": day, "prior": prior}


class LinkTests(unittest.TestCase):
    def test_exact_pay_does_not_infer_ex(self):
        args = ([event()], [evidence()], [source()])
        before = deepcopy(args)
        admitted, rejected, reasons = findings(*args)
        row, = admitted
        self.assertEqual(list(row), list(FINDING_FIELDS))
        self.assertEqual((row["match"], row["ex"], row["record"], row["rate"], row["due"]),
                         ("PAY", UNKNOWN, "2019-06-17", Fraction(189, 200), "2019-07-15"))
        self.assertEqual(reasons["107", "2019-06-14"], "DOCUMENTED_PAY")
        self.assertEqual(rejected, [])
        self.assertEqual(args, before)

    def test_nearby_pay_and_outside_do_not_link(self):
        for case in (event(hint="2019-07-16"), event(hint="OUTSIDE")):
            with self.subTest(case=case):
                admitted, rejected, _ = findings([case], [evidence()], [source()])
                self.assertEqual(len(rejected), 1)
                self.assertTrue(all(admitted[0][field] == UNKNOWN for field in ("match", "record", "ex", "rate", "due", "refs")))

    def test_explicit_december_ex_could_link_outside_only_in_test(self):
        day = "2019-12-13"
        cases = [event(day, "OUTSIDE")]
        facts = [evidence(day, ex=day, record="2019-12-16", rate="1.0125", due="2020-01-15")]
        admitted, rejected, reasons = findings(cases, facts, [source(document_date="2019-10-28")])
        self.assertEqual((admitted[0]["match"], admitted[0]["ex"], rejected), ("EX", day, []))
        row, = apply(cases, admitted, [position(day)], reasons)
        self.assertEqual(row["after_amount_usd"], Fraction(6399, 80))
        queue = checkpoints([row])
        self.assertEqual({row["asof"] for row in queue}, {day, "2019-12-31"})
        self.assertTrue(all(r["status"] == "AFTER_WINDOW" and r["nominal_due_usd"] == r["credited_usd"] == 0 for r in queue))

    def test_explicit_conflicting_ex_blocks_same_pay(self):
        cases = [event()]
        facts = [evidence(), evidence(ref="sol_4-other", ex="2019-06-13")]
        admitted, rejected, reasons = findings(cases, facts, [source(), source("sol_4-other")])
        self.assertEqual((admitted[0]["match"], admitted[0]["rate"], admitted[0]["due"]), (UNKNOWN, UNKNOWN, UNKNOWN))
        self.assertEqual(reasons["107", "2019-06-14"], "CONFLICTING_EX")
        self.assertEqual(len(rejected), 2)

    def test_conflicting_rate_does_not_remove_agreed_due(self):
        cases = [event()]
        facts = [evidence(), evidence(ref="sol_4-other", rate="1.0125")]
        admitted, _, reasons = findings(cases, facts, [source(), source("sol_4-other")])
        self.assertEqual((admitted[0]["rate"], admitted[0]["due"]), (UNKNOWN, "2019-07-15"))
        self.assertEqual(reasons["107", "2019-06-14"], "FIELD_CONFLICT")

    def test_wrong_identity_source_window_and_bad_amount_are_errors(self):
        invalid = (
            (evidence(anchor="other"), source(), "facts: чужой ключ"),
            (evidence(security_class="PREFERRED"), source(), "facts: неподтвержденный класс"),
            (evidence(ref="sol_4-missing"), source(), "facts: чужой ключ"),
            (evidence(), source(document_date="2022-01-01"), "sources: источник вне описи"),
            (evidence(rate="-1"), source(), "facts.rate"),
            (evidence(due="2019-02-31"), source(), "facts.due"),
        )
        for doc, link, error in invalid:
            with self.subTest(doc=doc, link=link), self.assertRaisesRegex(ValueError, error):
                findings([event()], [doc], [link])
        with self.assertRaisesRegex(ValueError, "facts: повторный ключ"):
            findings([event()], [evidence(), evidence()], [source()])

    def test_preserve_known_fields_and_never_credit_planned_payment(self):
        cases = [event(rate="1", due="2019-07-16")]
        admitted, _, reasons = findings(cases, [evidence()], [source()])
        row, = apply(cases, admitted, [position()], reasons)
        self.assertEqual((row["before_amount_usd"], row["after_amount_usd"], row["after_due"]), (79, 79, "2019-07-16"))
        steps = checkpoints([row])
        self.assertEqual([x["status"] for x in steps], ["PLANNED", "DUE_UNCONFIRMED", "DUE_UNCONFIRMED"])
        self.assertEqual([x["nominal_due_usd"] for x in steps], [0, 79, 79])
        self.assertTrue(all(x["credited_usd"] == 0 and x["payment_evidence"] == UNKNOWN for x in steps))


class ArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.out = Path(cls.temp.name) / "result"
        cls.summary = run(ROOT, cls.out)

    def test_archived_claims_and_unknown_total(self):
        june, sept, dec = self.summary["claims"]
        self.assertEqual([row["prior"] for row in (june, sept, dec)], [79, 86, 79])
        self.assertEqual(june["after_amount_usd"], Fraction(14931, 200))
        self.assertIsNone(june["before_amount_usd"])
        self.assertIsNone(june["change_usd"])
        self.assertIsNone(sept["after_amount_usd"])
        self.assertIsNone(dec["after_amount_usd"])
        self.assertEqual(self.summary["known_amount_after_usd"], Fraction(14931, 200))
        self.assertEqual(self.summary["unknown_amounts"], 2)
        self.assertIsNone(self.summary["total_amount_after_usd"])

    def test_december_candidate_does_not_leak_into_findings_or_cash(self):
        dec, = self.summary["candidates"]
        self.assertEqual((dec["due"], dec["due_window"], dec["amount_if_linked_usd"]),
                         ("2020-01-15", "AFTER_WINDOW", Fraction(6399, 80)))
        with (self.out / "findings.csv").open(newline="", encoding="utf-8") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), 3)
        self.assertEqual(tuple(rows[0]), FINDING_FIELDS)
        self.assertEqual(tuple(rows[2][f] for f in ("match", "ex", "record", "rate", "due", "refs")), (UNKNOWN,) * 6)
        with (self.out / "sources.csv").open(newline="", encoding="utf-8") as stream:
            sources = list(csv.DictReader(stream))
        self.assertEqual(tuple(sources[0]), SOURCE_FIELDS)
        self.assertTrue(all(len(row["sha256"]) == 64 for row in sources))
        with (self.out / "claim_calendar.csv").open(newline="", encoding="utf-8") as stream:
            queue = list(csv.DictReader(stream))
        self.assertTrue(all(r["asof"] <= "2019-12-31" and r["credited_usd"] == "0" for r in queue))
        self.assertEqual(next(r for r in queue if r["asof"] == "2019-07-15")["status"], "DUE_UNCONFIRMED")


if __name__ == "__main__":
    unittest.main()
