"""Проверки фиксаций тестового пакета и отчетности STOP"""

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
    def test_external_input_hash_and_path_are_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            path = root / "example.csv"
            path.write_bytes(b"column\nvalue\n")
            lock = object.__new__(run.Locked)
            lock.root, lock.used = root, {}
            lock.expected = {"example.csv": hashlib.sha256(path.read_bytes()).hexdigest()}
            self.assertEqual(lock.data("example.csv"), [{"column": "value"}])
            path.write_bytes(b"column\nchanged\n")
            with self.assertRaisesRegex(run.Stop, "SHA mismatch"):
                lock.read("example.csv")
            with self.assertRaisesRegex(run.Stop, "missing independent input SHA"):
                lock.read("other.csv")

    def test_pins_cover_both_paths_and_preserve_distinct_test_decisions(self):
        inputs = run.Locked(ROOT)
        run.load_access(inputs)
        engine = run.R26 + "results/terra_a/engine.py"
        self.assertEqual(inputs.used[engine], run.EXTRA[engine])
        _, slots = run.schedule(inputs)
        pins = run.index(inputs.data(run.SAMPLE), ("path", "model", "signal", "execution"))
        self.assertEqual(len(pins), 12)
        for model in ("H", "B", "M"):
            for signal in ("2019-12-31", "2020-01-31"):
                nominal, zero = (slots[(path, model, signal)] for path in ("nominal", "zero"))
                first = pins[("nominal", model, signal, nominal["execution"])]
                second = pins[("zero", model, signal, zero["execution"])]
                self.assertEqual((first["test_scope"], second["test_scope"]), ("R25_REPLAY_TEST", "FIXED_PACKET_TEST"))
                self.assertNotEqual(first["decision_sha256"], second["decision_sha256"])
                self.assertNotEqual(first["submission_sha256"], second["submission_sha256"])
                self.assertNotEqual(first["packet_commitment"], second["packet_commitment"])


class ResultTests(unittest.TestCase):
    def test_saved_fill_comparison_uses_exact_fractions(self):
        data = dict(model="H", signal="2019-12-31", execution="2020-01-02", security_id="CUSIP.TEST",
                    archived_fill="2", fill_price_usd="25/2", commission_usd="3/400")
        equal = dict(data, fill_price_usd="12.5", commission_usd="0.0075")
        run.compare_fill(data, equal)
        with self.assertRaisesRegex(run.Stop, "commission"):
            run.compare_fill(data, dict(equal, commission_usd="0.0076"))

    def test_build_failure_preserves_stop_key_and_action(self):
        error = run.Stop("synthetic failure", key={"path": "zero", "signal": "2020-01-31"}, action="verify_source")
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "out"
            with patch.object(run, "Locked", side_effect=error), self.assertRaises(run.Stop):
                run.main(ROOT, output)
            with (output / "issues.csv").open(newline="", encoding="utf-8") as file:
                row, = csv.DictReader(file)
            self.assertEqual((row["status"], row["path"], row["signal"], row["action"], row["reason"]),
                             ("STOP", "zero", "2020-01-31", "verify_source", "synthetic failure"))
            self.assertEqual(row["last_accepted_date"], "UNKNOWN")
            self.assertEqual(json.loads((output / "summary.json").read_text())["code_status"], "STOP")


if __name__ == "__main__":
    unittest.main(verbosity=2)
