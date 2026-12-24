"""Проверки фиксаций источников и сохранения STOP"""

import csv
import hashlib
import json
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))
import run


class LockTests(unittest.TestCase):
    def test_external_hash_and_path_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            source = root / "example.csv"
            source.write_bytes(b"column\nvalue\n")
            lock = object.__new__(run.Locked)
            lock.root, lock.used = root, {}
            lock.expected = {"example.csv": hashlib.sha256(source.read_bytes()).hexdigest()}
            self.assertEqual(lock.data("example.csv"), [{"column": "value"}])
            source.write_bytes(b"column\nchanged\n")
            with self.assertRaisesRegex(run.Stop, "SHA mismatch"):
                lock.read("example.csv")
            with self.assertRaisesRegex(run.Stop, "missing independent input SHA"):
                lock.read("unlisted.csv")


class SourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        inputs = run.Locked(ROOT)
        cls.data = {path: inputs.data(path) for path in (run.R29 + "inputs/slots.csv",
                    run.R30 + "results/terra_a/output/prices.csv", run.R32 + "inputs/events.csv",
                    run.R32 + "inputs/budgets.csv")}

    def test_source_unknown_and_scope_are_preserved(self):
        class Fake:
            def data(self, path):
                return SourceTests.data[path]
        source, events, budgets = run.verify_sources(Fake())
        self.assertEqual((len(source), len(events), len(budgets)), (43, 14, 9))

    def test_promoted_price_or_granted_slot_stops(self):
        class Fake:
            def __init__(self):
                self.data_rows = {path: [dict(row) for row in values] for path, values in SourceTests.data.items()}
            def data(self, path):
                return self.data_rows[path]
        changed = Fake()
        changed.data_rows[run.R30 + "results/terra_a/output/prices.csv"][0]["price_status"] = "OK"
        with self.assertRaises(run.Stop):
            run.verify_sources(changed)
        changed = Fake()
        changed.data_rows[run.R29 + "inputs/slots.csv"][0]["authorization"] = "GRANTED"
        with self.assertRaises(run.Stop):
            run.verify_sources(changed)

    def test_fraction_summary_separates_price_and_partial_fill(self):
        inputs = run.Locked(ROOT)
        _, events, budgets = run.verify_sources(inputs)
        values = run.residual.build(inputs.read)["residuals"]
        _, summaries = run.summaries(values, budgets, events)
        by_fraction = {Fraction(row["fill_fraction"]): row for row in summaries}
        for fraction in (Fraction(9, 10), Fraction(1, 2)):
            self.assertEqual((by_fraction[fraction]["scenarios"], by_fraction[fraction]["no_eligible_price"],
                              by_fraction[fraction]["positive_integer_with_eligible"]), (270, 108, 162))
        self.assertEqual((by_fraction[Fraction(1)]["no_eligible_price"],
                          by_fraction[Fraction(1)]["positive_integer_with_eligible"]), (108, 0))
class StopOutputTests(unittest.TestCase):
    def test_missing_source_retains_specific_path_and_action(self):
        rel = "research/hq_reviews/r31/results/terra_a/output/bounds.csv"
        original = Path.read_bytes

        def selective_read(path):
            if path == ROOT / rel:
                raise FileNotFoundError("synthetic missing input")
            return original(path)

        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "out"
            with patch.object(Path, "read_bytes", selective_read), self.assertRaises(run.Stop):
                run.main(ROOT, output)
            with (output / "issues.csv").open(newline="", encoding="utf-8") as file:
                issue, = csv.DictReader(file)
            self.assertEqual((issue["status"], issue["path"], issue["action"], issue["reason"], issue["last_accepted_date"]),
                             ("STOP", rel, "verify_input", "input unavailable", "UNKNOWN"))

    def test_archive_stop_retains_execution_date(self):
        error = run.Stop("synthetic archive failure", key={"model": "B", "signal": "2020-01-31",
                         "execution": "2020-02-03", "security_id": "CUSIP.TEST"}, action="verify_reference")
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "out"
            with patch.object(run, "Locked", side_effect=error), self.assertRaises(run.Stop):
                run.main(ROOT, output)
            with (output / "issues.csv").open(newline="", encoding="utf-8") as file:
                issue, = csv.DictReader(file)
            self.assertEqual((issue["status"], issue["model"], issue["signal"], issue["date"], issue["security_id"], issue["action"]),
                             ("STOP", "B", "2020-01-31", "2020-02-03", "CUSIP.TEST", "verify_reference"))
            self.assertEqual(json.loads((output / "summary.json").read_text())["code_status"], "STOP")


if __name__ == "__main__":
    unittest.main(verbosity=2)
