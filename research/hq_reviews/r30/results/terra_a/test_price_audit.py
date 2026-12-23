"""Проверка датированных источников и сохранения UNKNOWN"""

import copy
import sys
import unittest
from collections import Counter
from pathlib import Path


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))
import price_audit as audit


def read(path):
    return (ROOT / path).read_bytes()


class SourceAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables = audit._load(read)
        cls.rows = audit._audit(cls.tables)

    def test_pinned_sources_43_keys_and_unresolved_prices(self):
        rows = self.rows
        self.assertEqual(len(rows), 43)
        self.assertEqual(Counter(row["group"] for row in rows), {"CASH_CANDIDATE": 13, "PFE_MISSING_OR_BASIS": 30})
        self.assertEqual(Counter(row["event_status"] for row in rows), {"STOP": 14, "NO_SOURCE_ROW": 29})
        self.assertTrue(all(row["price_status"] == "UNKNOWN" and row["authorization"] == "NONE" and
                            row["admissible_close_usd"] == "" for row in rows))
        self.assertTrue(all(row["independent_market_quote"] == "NOT_ESTABLISHED" for row in rows))
        self.assertEqual({name for row in rows for name in row}, set(audit.FIELDS))
        self.assertTrue(all(set(row) == set(audit.FIELDS) for row in rows))

    def test_cash_flags_use_prior_anchors_separate_from_dividend(self):
        cash = [row for row in self.rows if row["group"] == "CASH_CANDIDATE"]
        self.assertEqual(len(cash), 13)
        for row in cash:
            self.assertEqual((row["source_rows"], row["s04_row_check"], row["cash_failure"], row["basis_failure"]),
                             ("1", "S04_ROW_MATCH", "true", "false"))
            self.assertGreater(audit._number(row["source_close_usd"]), 0)
            self.assertEqual(audit._number(row["share_factor_from_anchor"]), 1)
            self.assertEqual(row["unit_check_without_dividend_amount"], "CONDITIONAL_PRIOR_HOLDINGS_ANCHOR")
            self.assertEqual(row["basis_check_without_dividend_amount"], "PARTIAL_MODEL_FACTOR_AND_FLAG")
            self.assertEqual(row["date_check_without_dividend_amount"], "SOURCE_ROW_AND_SESSION_MATCH")
            self.assertEqual(row["independent_market_quote"], "NOT_ESTABLISHED")

    def test_spotlight_prices_and_rights_are_distinct(self):
        rows = {row["case"]: row for row in self.rows if row["case"]}
        expected = {"MRK_JUNE": ("76.3", "0.61"), "T_OCTOBER": ("28.61", "0.52"),
                    "MRK_DECEMBER": ("80.32", "0.65")}
        for key, values in expected.items():
            row = rows[key]
            self.assertEqual((row["source_close_usd"], row["dividend_candidate_usd"]), values)
            self.assertEqual((row["price_status"], row["event_status"], row["possible_after"]), ("UNKNOWN", "STOP", "1"))
        self.assertEqual(rows["T_OCTOBER"]["alternative_event_date"], "2020-10-09")
        self.assertEqual(rows["MRK_DECEMBER"]["planned_payment_date"], "2021-01-08")
        first = rows["PFE_FIRST_SESSION"]
        self.assertEqual((first["date"], first["execution_day"], first["active"]), ("2020-12-01", "1", "0"))
        self.assertEqual((first["source_close_usd"], first["s04_row_check"], first["last_provider_basis_event"]),
                         ("", "SOURCE_ROW_ABSENT", "2020-11-17"))
        self.assertEqual(first["mark_status"], "insufficient_published_nominal_anchors")
        pfe = [row for row in self.rows if row["group"] == "PFE_MISSING_OR_BASIS"]
        self.assertEqual(Counter(row["s04_row_check"] for row in pfe), {"SOURCE_ROW_ABSENT": 21, "S04_ROW_MATCH": 9})
        self.assertTrue(all(not row["source_close_usd"] and row["price_status"] == "UNKNOWN" for row in pfe))

    def test_synthetic_dividend_amount_does_not_change_price_checks(self):
        original = next(row for row in self.rows if row["case"] == "MRK_JUNE")
        for amount in ("", "1.22", "99.99"):
            data = copy.deepcopy(self.tables)
            record = next(row for row in data["dependencies"]
                          if row["signal"] == "2020-05-29" and row["date"] == "2020-06-12"
                          and row["symbol"] == "MRK")
            record["candidate_per_share_not_admitted"] = amount
            altered = next(row for row in audit._audit(data) if row["case"] == "MRK_JUNE")
            self.assertEqual(altered["dividend_candidate_usd"], amount)
            for field in ("source_close_usd", "price_status", "event_status", "authorization",
                          "unit_check_without_dividend_amount", "basis_check_without_dividend_amount",
                          "date_check_without_dividend_amount", "independent_market_quote"):
                self.assertEqual(altered[field], original[field])

    def test_every_pinned_input_rejects_modified_bytes(self):
        for path in audit.PINS:
            def altered(name):
                raw = read(name)
                return raw + b"X" if name == path else raw
            with self.subTest(path=path), self.assertRaises(audit.Stop) as caught:
                audit.build(altered)
            self.assertEqual(caught.exception.key, {"path": path})
            self.assertEqual(caught.exception.reason, "source SHA mismatch")

    def test_duplicate_missing_and_extra_keys_are_rejected(self):
        tables = copy.deepcopy(self.tables)
        tables["gaps"].append(dict(tables["gaps"][0]))
        with self.assertRaisesRegex(audit.Stop, "duplicate key"):
            audit._audit(tables)
        tables = copy.deepcopy(self.tables)
        tables["dependencies"].pop()
        with self.assertRaisesRegex(audit.Stop, "gap and dependency keys differ"):
            audit._audit(tables)
        tables = copy.deepcopy(self.tables)
        tables["closes"].pop()
        with self.assertRaisesRegex(audit.Stop, "source coverage"):
            audit._audit(tables)

    def test_price_status_and_dividend_data_cannot_be_substituted(self):
        changes = (
            ("gaps", lambda row: row["reason"] == "CASH_FAILURE", "price", "OK"),
            ("gaps", lambda row: row["reason"] == "CASH_FAILURE", "authorization", "GRANTED"),
            ("gaps", lambda row: row["symbol"] == "PFE", "source_close_usd", "0"),
            ("dependencies", lambda row: row["candidate_per_share_not_admitted"] == "0.61", "candidate_close_not_admitted", "0.61"),
            ("closes", lambda row: row["reason"] == "CASH_FAILURE", "admissible", "OK"),
        )
        for table, predicate, column, value in changes:
            with self.subTest(table=table, column=column):
                data = copy.deepcopy(self.tables)
                next(row for row in data[table] if predicate(row))[column] = value
                with self.assertRaises(audit.Stop):
                    audit._audit(data)

    def test_daily_factor_flag_date_and_anchor_mutations_stop(self):
        changes = (
            ("daily", lambda row: row["cash_failure"] is True, "cash_failure", False),
            ("daily", lambda row: row["cash_failure"] is True, "basis_failure", True),
            ("daily", lambda row: row["cash_failure"] is True, "share_factor_from_anchor", 2.0),
            ("daily", lambda row: row["cash_failure"] is True, "date", "2021-01-04"),
            ("marks", lambda row: row["security_id"] == "CUSIP.58933Y105" and row["signal"] == "2020-05-29", "anchor_count", "0.0"),
            ("marks", lambda row: row["security_id"] == "CUSIP.58933Y105" and row["signal"] == "2020-05-29", "latest_anchor_published_at_utc", "2021-01-04T00:00:00+00:00"),
        )
        for table, predicate, column, value in changes:
            with self.subTest(table=table, column=column):
                data = copy.deepcopy(self.tables)
                next(row for row in data[table] if predicate(row))[column] = value
                with self.assertRaises(audit.Stop):
                    audit._audit(data)

    def test_no_invented_price_when_s04_row_disappears_or_duplicates(self):
        data = copy.deepcopy(self.tables)
        target = next(row for row in data["daily"] if row["cash_failure"] is True)
        data["daily"].remove(target)
        with self.assertRaises(audit.Stop):
            audit._audit(data)
        data = copy.deepcopy(self.tables)
        data["daily"].append(dict(data["daily"][0]))
        with self.assertRaisesRegex(audit.Stop, "duplicate key"):
            audit._audit(data)


if __name__ == "__main__":
    unittest.main(verbosity=2)
