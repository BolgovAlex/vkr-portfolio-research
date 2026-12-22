"""Проверки фиксации входа, описи и сохранения STOP"""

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
    def test_used_input_tampering_and_unlisted_path_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            source = root / "example.csv"
            source.write_bytes(b"column\nvalue\n")
            lock = object.__new__(run.Locked)
            lock.root, lock.used = root, {}
            lock.expected = {"example.csv": hashlib.sha256(source.read_bytes()).hexdigest()}
            self.assertEqual(lock.data("example.csv"), [{"column": "value"}])
            source.write_bytes(b"column\nchanged\n")
            with self.assertRaisesRegex(ValueError, "SHA mismatch"):
                lock.read("example.csv")
            with self.assertRaisesRegex(ValueError, "missing independent input SHA"):
                lock.read("unlisted.csv")


class PacketTests(unittest.TestCase):
    def test_all_twelve_packages_prepared_before_prices(self):
        inputs = run.Locked(ROOT)
        original_read = inputs.read
        forbidden = {run.R25 + "results/terra_a/closes.csv", run.R27 + "inputs/conditions.csv"}

        def guarded(path):
            if path in forbidden:
                raise AssertionError("price or condition read before packet verification")
            return original_read(path)

        with patch.object(inputs, "read", side_effect=guarded):
            packets = run.prepare_packets(inputs)
        self.assertEqual(len(packets), 12)
        self.assertEqual((len(packets["prefix"].orders), len(packets["full"].orders)), (30, 64))
        self.assertTrue(all(not packets[key].orders for key in packets if key not in ("prefix", "full")))
        self.assertEqual(len({key for key in packets if key not in ("prefix", "full")}), 10)


class StopOutputTests(unittest.TestCase):
    def test_stop_keeps_key_action_and_reason(self):
        error = run.quote.Stop("synthetic calendar missing", key={"model": "H", "signal": "2020-05-29", "date": "2020-06-12", "security_id": "CUSIP.TEST"}, action="open_window_calendar")
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "out"
            with patch.object(run.quote, "bridge", side_effect=error), self.assertRaises(run.quote.Stop):
                run.main(ROOT, output)
            with (output / "issues.csv").open(newline="", encoding="utf-8") as handle:
                issue, = csv.DictReader(handle)
            for name, value in error.key.items():
                self.assertEqual(issue[name], value)
            self.assertEqual((issue["status"], issue["dependent_action"], issue["reason"]), ("STOP", error.action, error.reason))
            self.assertEqual(json.loads((output / "summary.json").read_text())["code_status"], "STOP")


if __name__ == "__main__":
    unittest.main(verbosity=2)
