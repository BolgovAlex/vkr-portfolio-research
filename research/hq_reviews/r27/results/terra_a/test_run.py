"""Искусственные тесты происхождения состояния и стыка с отметкой Sol 1."""

import copy
import csv
import hashlib
import importlib.util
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

spec = importlib.util.spec_from_file_location("r26_runner_for_r27_tests", ROOT / "research/hq_reviews/r26/results/terra_a/run.py")
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class StateInputs:
    def __init__(self):
        signal = "2019-12-31"
        universe = [dict(signal=signal, security_id=f"CUSIP.{i:09d}", active="1") for i in range(16)]
        marks = [dict(signal=signal, security_id=row["security_id"], active="1", signal_at_utc=signal + "T23:00:00+00:00",
                      next_session="2020-01-02", mark_usd="2.50") for row in universe]
        expanded = [dict(row, admission="CONDITIONAL", nominal_mark_admitted="1", mark_status="conditional_nominal_close") for row in marks]
        holdings = [dict(model=m, signal=signal, security_id=row["security_id"], held_shares="0", mark_usd="2.5") for m in "BHM" for row in universe]
        states = [dict(model=m, signal=signal, nav_usd="100000", settled_usd="100000", unsettled_usd="0", rights_usd="0") for m in "BHM"]
        self.content = {
            run.R26 + "results/sol_1/output/holdings.csv": holdings,
            run.R26 + "results/sol_1/output/state.csv": states,
            run.R25 + "inputs/universe.csv": universe,
            run.R25 + "results/sol_1/output/marks.csv": expanded,
            run.R26 + "results/sol_1/output/marks.csv": marks,
        }

    def data(self, path):
        return copy.deepcopy(self.content[path])


class StateTests(unittest.TestCase):
    def setUp(self):
        self.inputs = StateInputs()
        self.signal = ("2019-12-31",)

    def verify(self):
        return run.verified_state(self.inputs, runner, self.signal)

    def test_six_field_mark_joins_admitted_source(self):
        holdings, marks, _ = self.verify()
        self.assertEqual((len(holdings), len(marks)), (48, 16))

    def test_mismatched_or_missing_mark_is_stop(self):
        marks = self.inputs.content[run.R26 + "results/sol_1/output/marks.csv"]
        marks[0]["mark_usd"] = "2.51"
        with self.assertRaisesRegex(ValueError, "mark differs"):
            self.verify()
        marks.pop(0)
        with self.assertRaisesRegex(ValueError, "marks do not cover"):
            self.verify()

    def test_unadmitted_original_and_nav_mismatch_are_stop(self):
        expanded = self.inputs.content[run.R25 + "results/sol_1/output/marks.csv"]
        expanded[0]["nominal_mark_admitted"] = "0"
        with self.assertRaisesRegex(ValueError, "unadmitted mark"):
            self.verify()
        expanded[0]["nominal_mark_admitted"] = "1"
        states = self.inputs.content[run.R26 + "results/sol_1/output/state.csv"]
        states[0]["nav_usd"] = "99999"
        with self.assertRaisesRegex(ValueError, "NAV differs"):
            self.verify()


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


class StopOutputTests(unittest.TestCase):
    def test_packet_and_calendar_stop_keep_known_keys_and_actions(self):
        failures = [
            ("prepare", run.bridge.Stop("order commitment", key={"model": "H", "signal": "2020-01-31", "execution": "2020-02-03"}, action="verify_packet_manifest")),
            ("open_window", run.bridge.Stop("sessions missing for signal", key={"signal": "2019-12-31", "execution": "2020-01-02"}, action="open_window_calendar")),
        ]
        for target, error in failures:
            with self.subTest(target=target), tempfile.TemporaryDirectory() as tmp:
                output = Path(tmp) / "out"
                with patch.object(run.bridge, target, side_effect=error), self.assertRaises(run.bridge.Stop):
                    run.main(ROOT, output)
                with (output / "issues.csv").open(newline="", encoding="utf-8") as handle:
                    issues = list(csv.DictReader(handle))
                self.assertEqual(len(issues), 1)
                for name, value in error.key.items():
                    self.assertEqual(issues[0][name], value)
                self.assertEqual((issues[0]["status"], issues[0]["dependent_action"], issues[0]["reason"]),
                                 ("STOP", error.action, error.reason))
                self.assertEqual(json.loads((output / "summary.json").read_text())["code_status"], "STOP")


if __name__ == "__main__":
    unittest.main(verbosity=2)
