import csv
import unittest
from pathlib import Path

import income
import prepare


def read(name):
    with (Path(__file__).parent / "shared" / (name + ".csv")).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


class Inputs(unittest.TestCase):
    def test_submit_first(self):
        for r in read("submitted"):
            self.assertTrue({"filled", "close_cents", "fee_micro", "release"}.isdisjoint(r))

    def test_conflict(self):
        with self.assertRaises(ValueError):
            list(prepare.pair([{"security_id": "old"}], [{"issue": "1"}], {"old": "2"}, {}))

    def test_timing(self):
        full, _ = income.documented(
            read("calendar"), read("accruals"), read("settlements"), read("patches")
        )
        recorded = income.recorded(read("calendar"), read("entries"))
        for d, r in zip(full, recorded, strict=True):
            self.assertEqual(d["rights_unknown"], d["date"] >= "2020-10-08")
            self.assertEqual(d["cash_unknown"], d["date"] >= "2020-11-02")
            if d["date"] < "2020-10-08":
                self.assertEqual(d, r)
            self.assertFalse(r["rights_unknown"] or r["cash_unknown"])

    def test_paid(self):
        records = read("entries")
        bad = next(r for r in records if r["kind"] == "paid")
        bad["amount_micro"] = str(int(bad["amount_micro"]) + 1)
        with self.assertRaises(ValueError):
            income.recorded(read("calendar"), records)

    def test_totals(self):
        entries = income.recorded(read("calendar"), read("entries"))
        balances = {(v["model"], v["date"]): int(v["rights_micro"]) for v in read("controls")}
        for r in entries:
            self.assertEqual(r["known_rights_micro"], balances[r["model"], r["date"]])
