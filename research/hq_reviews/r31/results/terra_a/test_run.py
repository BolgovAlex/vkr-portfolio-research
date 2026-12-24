"""Проверки источников, допуска и сохранения STOP"""

import csv
import hashlib
import json
import sys
import tempfile
import unittest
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
                    run.R30 + "results/terra_a/output/prices.csv", run.R31 + "inputs/events.csv")}

    def test_43_unknown_and_14_stop_are_preserved(self):
        class Fake:
            def data(self, path):
                return SourceTests.data[path]
        source, events = run.verify_sources(Fake())
        self.assertEqual((len(source), len(events)), (43, 14))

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


class StopOutputTests(unittest.TestCase):
    def test_archive_reference_stop_preserves_execution_date(self):
        original = run.archive_check._read

        def altered_fill(read, path):
            rows = original(read, path)
            if path == run.archive_check.FILLS:
                row = next(item for item in rows if item["model"] == "B" and item["signal"] == "2020-01-31"
                           and item["security_id"] == "CUSIP.025537101")
                row["archived_fill"] = "0"
            return rows

        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "out"
            with patch.object(run.archive_check, "_read", side_effect=altered_fill), self.assertRaises(run.archive_check.Stop):
                run.main(ROOT, output)
            with (output / "issues.csv").open(newline="", encoding="utf-8") as file:
                issue, = csv.DictReader(file)
            self.assertEqual((issue["status"], issue["model"], issue["signal"], issue["date"],
                              issue["security_id"], issue["action"], issue["last_accepted_date"]),
                             ("STOP", "B", "2020-01-31", "2020-02-03", "CUSIP.025537101", "verify_reference", "UNKNOWN"))

    def test_missing_source_retains_specific_path_and_action(self):
        rel = "research/hq_reviews/r26/inputs/carry.csv"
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

    def test_failed_build_retains_key_reason_and_unknown_last_date(self):
        error = run.Stop("synthetic failure", key={"signal": "2020-06-30", "security_id": "CUSIP.TEST"}, action="verify_source")
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "out"
            with patch.object(run, "Locked", side_effect=error), self.assertRaises(run.Stop):
                run.main(ROOT, output)
            with (output / "issues.csv").open(newline="", encoding="utf-8") as file:
                issue, = csv.DictReader(file)
            self.assertEqual((issue["status"], issue["signal"], issue["security_id"], issue["action"], issue["last_accepted_date"]),
                             ("STOP", "2020-06-30", "CUSIP.TEST", "verify_source", "UNKNOWN"))
            self.assertEqual(json.loads((output / "summary.json").read_text())["code_status"], "STOP")


if __name__ == "__main__":
    unittest.main(verbosity=2)
