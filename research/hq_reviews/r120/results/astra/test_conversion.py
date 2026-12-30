"""Проверки реальных строк и арифметики, без сети и проводок"""

import importlib.util
import json
import unittest
from copy import deepcopy
from fractions import Fraction as F
from pathlib import Path


def load():
    spec = importlib.util.spec_from_file_location("astra120", Path(__file__).with_name("run.py"))
    if not spec or not spec.loader:
        raise ImportError("run")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


run = load()
api = run.api
ROOT = Path(__file__).resolve().parents[5]


class ConversionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = (run.HERE/"facts.json").read_bytes()
        cls.events = json.loads(cls.raw)["events"]
        cls.tables = run.inputs(ROOT)
        cls.output = run.compile_all(cls.raw, cls.tables)

    def inputs(self, symbol):
        event = self.events[symbol]
        key = api.case_id(event)
        term, bound = [next(row for row in rows if row["event_id"] == key)
                       for rows in self.tables[:2]]
        patches = [r for r in self.output["patches"] if r["case_id"] == key]
        return event, term, bound, patches

    def terms(self, symbol):
        return api.checked_terms(*self.inputs(symbol))

    def test_patch_contract(self):
        patches = self.output["patches"]
        self.assertEqual(len(api.unique(patches, ("case_id", "field"))), 16)
        fields = "case_id field old new unit status evidence_id known_at scope".split()
        for row in patches:
            self.assertEqual(list(row), fields)
            self.assertEqual((row["status"], row["known_at"], row["scope"]),
                             ("DOCUMENTED", "UNKNOWN", "RETROSPECTIVE"))
            if row["field"] in ("economic_from", "cash", "ratio"):
                self.assertEqual(row["new"], row["old"])
            else:
                self.assertEqual(row["old"], "UNKNOWN")
        self.assertEqual(sum(r["new"] != r["old"] for r in patches), 7)

    def test_binding_of_common_shares(self):
        self.assertEqual(self.terms("AGC")["old_cusip"], "026351106")
        self.assertEqual(self.terms("AGC")["successor_cusip"], "026874107")
        self.assertEqual(self.terms("CBE")["old_cusip"], "G24140108")
        self.assertEqual(self.terms("CBE")["successor_cusip"], "G29183103")
        self.assertEqual(self.terms("HET")["old_cusip"], "413619107")
        self.assertNotIn("successor_cusip", self.terms("HET"))
        self.assertNotIn("fraction_rule", self.terms("HET"))

    def test_preserve_first_proven_openings(self):
        expected = [("2001-08-29", "2001-08-30"), ("2008-01-28", "2008-01-29"),
                    ("2012-11-30", "2012-12-03")]
        rows = self.output["openings"]
        for (gap, proven), before, after in zip(expected, rows[::2], rows[1::2], strict=True):
            self.assertEqual((before["day"], before["state"]), (gap, "PENDING"))
            self.assertIsNone(before["cash_claim"])
            self.assertIsNone(before["fraction_claim"])
            self.assertEqual((after["day"], after["state"]), (proven, "REPLACED"))
            for entry in (before, after):
                self.assertEqual(entry["old_order_allowed"], "NO")
                self.assertEqual(entry["free_cash_delta"], 0)
                self.assertEqual(entry["successor_available_delta"], 0)

    def test_fixed_and_contingent(self):
        a, h, c = self.output["openings"][1::2]
        self.assertEqual((a["cash_claim"], a["whole_claim"], a["fraction_claim"]), (0, 0, F(579, 1000)))
        self.assertEqual((c["cash_claim"], c["fraction_claim"]), (F(783, 20), F(77479, 100000)))
        self.assertIsNone(a["total_cash_claim"])
        self.assertIsNone(c["total_cash_claim"])
        self.assertEqual((h["total_cash_claim"], h["fraction_claim"], h["fraction_usd"]), (90, 0, 0))

    def test_quantity_unknown_zero_and_invalid(self):
        for symbol in self.events:
            terms = self.terms(symbol)
            self.assertIsNone(api.split(terms, None))
            self.assertEqual(api.split(terms, 0), (0, 0, 0))
            self.assertEqual(api.fraction_usd(terms, 0), 0)
            for bad in (-1, True, 1.0, "1"):
                with self.assertRaises(ValueError):
                    api.split(terms, bad)

    def test_aig_holder_aggregation(self):
        a = self.terms("AGC")
        self.assertEqual(api.split(a, 2), (0, 1, F(158, 1000)))
        self.assertEqual(api.split(a, 1000), (0, 579, 0))
        self.assertEqual(api.fraction_usd(a, 1000), 0)
        # Условные числа только для проверки пяти слагаемых
        self.assertEqual(api.fraction_usd(a, 2, previous_five=(1, 2, 3, 4, "5.5")),
                         F(158, 1000)*F(31, 10))
        self.assertIsNone(api.fraction_usd(a, 2, previous_five=(1, 2, 3, 4, "")))
        with self.assertRaises(ValueError):
            api.fraction_usd(a, 2, previous_five=(1, 2, 3, 4))

    def test_cooper_fraction_weight(self):
        c = self.terms("CBE")
        self.assertEqual(api.split(c, 2), (F("78.30"), 1, F("0.54958")))
        self.assertEqual(api.fraction_usd(c, 100000), 0)
        self.assertEqual(api.fraction_usd(c, 2, agent_pool=(7, "1.25")), 7*F("0.54958")/F("1.25"))
        self.assertIsNone(api.fraction_usd(c, 1, agent_pool=(7, "UNKNOWN")))
        with self.assertRaises(ValueError):
            api.fraction_usd(c, 1, agent_pool=(7, "0.5"))

    def test_crossed_pricing_inputs(self):
        with self.assertRaises(ValueError):
            api.fraction_usd(self.terms("CBE"), 1, previous_five=[1]*5)
        with self.assertRaises(ValueError):
            api.fraction_usd(self.terms("AGC"), 1, agent_pool=(1, 1))
        with self.assertRaises(ValueError):
            api.fraction_usd(self.terms("AGC"), 1, previous_five=[1.0]*5)

    def test_tampered_key_date_or_terms(self):
        event, term, bound, _ = self.inputs("CBE")
        for change in (dict(issue="HET-200801"), dict(gap="2012-12-03"), dict(successor="AIG"),
                       dict(event_id="OTHER"), dict(cash=""), dict(ratio="1")):
            with self.assertRaises(ValueError):
                api.compile_case(event, dict(term, **change), bound)
        for change in (dict(effective="2012-12-03"), dict(economic_from="2012-11-30")):
            with self.assertRaises(ValueError):
                api.compile_case(event, term, dict(bound, **change))

    def test_tampered_patch_or_basis(self):
        event, term, bound, rows = self.inputs("AGC")
        for change in (dict(scope="KNOWN_BY_SIGNAL"), dict(evidence_id="OTHER"),
                       dict(known_at="2001-08-29T09:00:00-04:00"), dict(new="2001-08-29")):
            with self.assertRaises(ValueError):
                api.checked_terms(event, term, bound, [dict(rows[0], **change), *rows[1:]])
        for bad in (rows[1:], rows+[rows[-1]], self.inputs("HET")[3]):
            with self.assertRaises(ValueError):
                api.checked_terms(event, term, bound, bad)

    def test_evidence_revision_locked(self):
        for key in (b"026351106", b"2001-08-29", b"y52944e8-k.txt", b"0.77479"):
            with self.assertRaises(ValueError):
                run.compile_all(self.raw.replace(key, b"wrong", 1), self.tables)
        tables = deepcopy(self.tables)
        tables[2][0]["economic_inactive_from_session"] = "UNKNOWN"
        with self.assertRaises(ValueError):
            run.compile_all(self.raw, tables)

    def test_source_links_and_budget(self):
        for event in self.events.values():
            key = api.case_id(event)
            year = int(event["effective"][:4])
            log = [r for r in self.output["search"] if r["case_id"] == key]
            docs = [r["target"] for r in log if r["kind"] == "DOCUMENT"]
            self.assertLessEqual(len(docs), 8)
            self.assertEqual(len(docs), len(set(docs)))
            self.assertLessEqual(sum(r["kind"] == "SEARCH" for r in log), 3)
            for s in self.output["sources"]:
                if s["case_id"] == key:
                    self.assertIn(s["url"], docs)
                    self.assertLessEqual(abs(int(s["document_date"][:4])-year), 1)
                    self.assertTrue(s["fact"] and s["locator"])
                    self.assertEqual(s["sha256"], "UNKNOWN")
