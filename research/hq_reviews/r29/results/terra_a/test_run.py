"""Проверки независимых фиксаций, расписания и STOP"""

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


class ScheduleTests(unittest.TestCase):
    def test_fixed_schedule_and_archived_group_commitments(self):
        inputs = run.Locked(ROOT)
        _, slots, windows = run.verify_schedule(inputs)
        self.assertEqual((len(slots), len(windows)), (72, 12))
        self.assertTrue(all(row["authorization"] == "NOT_GRANTED" for row in slots.values()))
        pins = run.index(inputs.data(run.SAMPLE_PINS), ("model", "signal", "execution"))
        self.assertEqual(len(pins), 6)
        packet_pins = run.index(inputs.data(run.PACKET_PINS), ("path", "model", "signal", "execution"))
        self.assertEqual(set(packet_pins), {(path, *key) for path in ("nominal", "zero") for key in pins})
        for (model, signal, _), row in pins.items():
            a = run.access.holdings_commitment("nominal", model, signal, "1", row["holdings_sha256"])
            b = run.access.holdings_commitment("zero", model, signal, "1", row["holdings_sha256"])
            self.assertEqual((a, b), (row["nominal_holdings_commitment"], row["zero_holdings_commitment"]))
            self.assertNotEqual(a, b)
        for (path, model, signal, execution), row in packet_pins.items():
            old = pins[(model, signal, execution)]
            self.assertEqual((row["orders_sha256"], row["packets_sha256"]),
                             (old["orders_sha256"], old["packets_sha256"]))
            commitment = run.access.packet_commitment(path, model, signal, execution,
                                                      row["orders_sha256"], row["packets_sha256"])
            self.assertEqual(commitment, row["commitment_sha256"])

    def test_granted_or_duplicate_slot_cannot_pass(self):
        inputs = run.Locked(ROOT)
        slot_bytes = inputs.read(run.R29 + "inputs/slots.csv")
        actual = run.rows(slot_bytes)
        fields = tuple(actual[0])
        windows = inputs.data(run.R25 + "inputs/windows.csv")

        class Fake:
            def __init__(self, data):
                self.data_rows = data

            def read(self, _):
                return run.csv_bytes(self.data_rows, fields)

            def data(self, _):
                return windows

        altered = [dict(row) for row in actual]
        altered[0]["authorization"] = "GRANTED"
        with self.assertRaisesRegex(ValueError, "authorization"):
            run.verify_schedule(Fake(altered))
        altered = [dict(row) for row in actual]
        altered[-1] = dict(altered[0])
        with self.assertRaises(ValueError):
            run.verify_schedule(Fake(altered))


class StopOutputTests(unittest.TestCase):
    def test_stop_keeps_path_key_action_and_reason(self):
        error = run.prices.Stop("synthetic source failure", key={"path": "zero", "signal": "2020-05-29", "date": "2020-06-12", "security_id": "CUSIP.TEST"}, action="validate_source")
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "out"
            with patch.object(run.prices, "build", side_effect=error), self.assertRaises(run.prices.Stop):
                run.main(ROOT, output)
            with (output / "issues.csv").open(newline="", encoding="utf-8") as handle:
                issue, = csv.DictReader(handle)
            for name, value in error.key.items():
                self.assertEqual(issue[name], value)
            self.assertEqual((issue["status"], issue["dependent_action"], issue["reason"]), ("STOP", error.action, error.reason))
            self.assertEqual(json.loads((output / "summary.json").read_text())["code_status"], "STOP")


if __name__ == "__main__":
    unittest.main(verbosity=2)
