"""Проверки фиксаций, границ и сохранения STOP"""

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
            self.assertEqual(lock.read("example.csv"), b"column\nvalue\n")
            source.write_bytes(b"column\nchanged\n")
            with self.assertRaisesRegex(run.Stop, "SHA mismatch"):
                lock.read("example.csv")
            with self.assertRaisesRegex(run.Stop, "missing independent input SHA"):
                lock.read("unlisted.csv")


class SavedSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inputs = run.Locked(ROOT)
        cls.values = run.depth.build(cls.inputs.read)

    def test_prior_unknown_and_64_separate_orders(self):
        prior = run.prior_limits(self.inputs)
        self.assertEqual((prior["source_unknown_prices"], prior["source_event_stop"], prior["schedule_authorization"]),
                         (43, 14, "NOT_GRANTED"))
        books = run.verify_and_summarize(self.values)
        self.assertEqual(len(books), 6)
        self.assertEqual({(row["model"], row["side"]): row["orders"] for row in books},
                         {("B", "BUY"): 14, ("B", "SELL"): 6, ("H", "BUY"): 18,
                          ("H", "SELL"): 4, ("M", "BUY"): 18, ("M", "SELL"): 4})

    def test_boundary_tampering_is_rejected(self):
        altered = [dict(row) for row in self.values]
        altered[0]["required_first_shares"] = int(altered[0]["required_first_shares"]) - 1
        with self.assertRaises(run.Stop):
            run.verify_and_summarize(altered)

    def test_r32_partial_example_keeps_six_uncovered(self):
        row, = run.r32_compatibility(self.inputs)
        self.assertEqual((row["modeled_covered_shares"], row["modeled_uncovered_shares"], row["r32_residual_shares"]), (4, 6, 6))
        self.assertEqual((row["scope"], row["authorization"]), ("TEST_ONLY", "NOT_GRANTED"))


class StopOutputTests(unittest.TestCase):
    def test_missing_source_retains_specific_path_and_action(self):
        rel = "research/hq_reviews/r25/pilot/nominal/full/orders.csv"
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

    def test_execution_date_is_kept_in_stop(self):
        error = run.Stop("synthetic archive failure", key={"model": "B", "signal": "2020-01-31",
                         "execution": "2020-02-03", "security_id": "CUSIP.TEST"}, action="verify_source")
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "out"
            with patch.object(run, "Locked", side_effect=error), self.assertRaises(run.Stop):
                run.main(ROOT, output)
            with (output / "issues.csv").open(newline="", encoding="utf-8") as file:
                issue, = csv.DictReader(file)
            self.assertEqual((issue["status"], issue["model"], issue["signal"], issue["date"], issue["security_id"], issue["action"]),
                             ("STOP", "B", "2020-01-31", "2020-02-03", "CUSIP.TEST", "verify_source"))
            self.assertEqual(json.loads((output / "summary.json").read_text())["code_status"], "STOP")


if __name__ == "__main__":
    unittest.main(verbosity=2)
