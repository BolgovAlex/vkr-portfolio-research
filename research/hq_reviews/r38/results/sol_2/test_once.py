"""Авторские проверки общего прохода и его границы вызова"""

from dataclasses import replace
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r36.results.sol_2 import attempt
from research.hq_reviews.r37.results.sol_2 import fixtures as previous, process_call, single_pass as batch
from research.hq_reviews.r38.results.sol_2 import fixtures, once


class OnceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.work = self.root / "pass"
        self.calls, self.runtime = fixtures.fixture(self.root / "files")

    def journal(self):
        return json.loads((self.work / "journal.json").read_bytes())

    def test_complete_order_budget_and_freeze(self):
        result, trace = fixtures.exercise(self.work, self.calls, self.runtime)
        self.assertEqual(set(result), {"status", "reason", "reports", "diagnostics"})
        self.assertEqual((result["status"], result["reason"]), ("PASS", ""))
        self.assertEqual(trace, dict.fromkeys(("invoked", "verified", "diagnosed"), ["H", "B", "M"]))
        journal = self.journal()
        self.assertEqual(list(journal["frozen"]), ["H", "B", "M"])
        phases = [row["phase"] for row in journal["records"]]
        self.assertLess(max(i for i, phase in enumerate(phases) if phase == "VERIFIED"), phases.index("FROZEN"))
        self.assertLess(phases.index("FROZEN"), phases.index("DIAGNOSED"))
        self.assertEqual(journal["remaining"], dict.fromkeys(attempt.MAXIMUM, 0))
        budgets = [row for row in journal["records"] if row["phase"] == "RESERVED"]
        self.assertEqual([row["budget_before"]["calls"] for row in budgets], [3, 2, 1])
        self.assertEqual([row["budget_after"]["calls"] for row in budgets], [2, 1, 0])
        for model in batch.MODELS:
            self.assertEqual((self.work / "verified" / f"{model}.csv").read_bytes(), previous.target(model))

    def test_last_book_refusal_never_calls_diagnose(self):
        result, trace = fixtures.exercise(self.work, self.calls, self.runtime, "last_proof_refused")
        self.assertEqual((result["status"], result["reason"]), ("STOP", "test_last_proof_refused"))
        self.assertEqual(trace["verified"], ["H", "B", "M"])
        self.assertEqual(trace["diagnosed"], [])
        self.assertEqual(result["diagnostics"], {})
        self.assertEqual({key: value["status"] for key, value in result["reports"].items()},
                         {"H": "PASS", "B": "PASS", "M": "STOP"})
        self.assertEqual(self.journal()["frozen"], {})
        self.assertEqual(self.journal()["remaining"], dict.fromkeys(attempt.MAXIMUM, 0))
        self.assertEqual({p.stem: p.read_bytes() for p in (self.work / "verified").iterdir()},
                         {m: previous.target(m) for m in ("H", "B")})

    def test_interrupt_and_restart_preserve_earlier_bytes_and_spent_budget(self):
        result, trace = fixtures.exercise(self.work, self.calls, self.runtime, "interruption")
        self.assertEqual((result["status"], result["reason"], trace["invoked"]), ("STOP", "interrupted", ["H", "B"]))
        self.assertEqual(result["reports"]["M"]["status"], "UNKNOWN")
        self.assertEqual(self.journal()["remaining"], dict(calls=1, kelly=0, markowitz=4, retries=0))
        self.assertFalse(any(row.get("model") == "B" and row["phase"] == "RETURNED" for row in self.journal()["records"]))
        saved = (self.work / "journal.json").read_bytes()
        again, trace = fixtures.exercise(self.work, self.calls, self.runtime)
        self.assertEqual((again["status"], again["reason"]), ("STOP", "repeated_start"))
        self.assertFalse(any(trace.values()))
        self.assertEqual((self.work / "journal.json").read_bytes(), saved)
        self.assertEqual((self.work / "verified/H.csv").read_bytes(), previous.target("H"))

    def test_abrupt_exit_leaves_the_reservation(self):
        class Cut(BaseException):
            pass

        invoke = Mock(side_effect=Cut)
        with self.assertRaises(Cut):
            once.run_once(self.calls, self.runtime, self.work, Mock(), Mock(), invoke)
        self.assertEqual(self.journal()["records"][-1]["phase"], "RESERVED")
        self.assertEqual(self.journal()["remaining"]["calls"], 2)
        saved = (self.work / "journal.json").read_bytes()
        again = once.run_once(self.calls, self.runtime, self.work, Mock(), Mock(), invoke)
        self.assertEqual((again["status"], again["reason"]), ("STOP", "repeated_start"))
        self.assertEqual(invoke.call_count, 1)
        self.assertEqual((self.work / "journal.json").read_bytes(), saved)

    def test_process_table_is_only_a_post_verification_comparison(self):
        result, trace = fixtures.exercise(self.work, self.calls, self.runtime, "targets_disagree")
        self.assertEqual((result["status"], result["reason"]), ("STOP", "process_targets_disagree"))
        self.assertEqual(trace["verified"], ["H", "B"])
        self.assertEqual(trace["diagnosed"], [])
        self.assertEqual(result["diagnostics"], {})
        row, = [r for r in self.journal()["records"] if r["phase"] == "RETURNED" and r["model"] == "B"]
        self.assertIn("evidence/targets.csv", row["files_sha256"])
        self.assertNotEqual(row["files_sha256"]["evidence/targets.csv"], attempt.digest(previous.target("B")))
        self.assertFalse((self.work / "verified/B.csv").exists())

    def test_process_table_can_be_absent(self):
        result, trace = fixtures.exercise(self.work, self.calls, self.runtime, "optional_targets_absent")
        self.assertEqual((result["status"], trace["diagnosed"]), ("PASS", ["H", "B", "M"]))

    def test_collective_preflight_stops_before_the_first_reservation(self):
        for name, status, reason in (
                ("unprepared_last", "STOP", "workspace_changed"),
                ("environment_missing", "UNKNOWN", "runtime_unattested")):
            with self.subTest(case=name):
                calls, runtime = fixtures.fixture(self.root / name / "files")
                work = self.root / name / "pass"
                result, trace = fixtures.exercise(work, calls, runtime, name)
                self.assertEqual((result["status"], result["reason"]), (status, reason))
                self.assertFalse(any(trace.values()))
                self.assertFalse(work.exists())
                self.assertEqual(result["diagnostics"], {})

    def test_incomplete_process_output_stays_unknown(self):
        result, trace = fixtures.exercise(self.work, self.calls, self.runtime, "missing_evidence")
        self.assertEqual((result["status"], result["reason"]), ("UNKNOWN", "incomplete_payload"))
        self.assertEqual(trace["verified"], ["H"])
        self.assertEqual(result["reports"]["B"]["status"], "UNKNOWN")
        self.assertEqual(result["reports"]["M"]["status"], "UNKNOWN")

    def test_changed_proof_bytes_with_a_new_receipt_fail_process_binding(self):
        original = process_call.call_once

        def changed(call, observed, log, invoke):
            book = original(call, observed, log, invoke)
            if call.job["model"] == "H":
                payload = book.payload | {"proof.json": b"substitute"}
                receipt = book.receipt | {"files_sha256": book.receipt["files_sha256"] |
                                           {"proof.json": attempt.digest(payload["proof.json"])}}
                return replace(book, payload=payload, receipt=receipt)
            return book

        with patch.object(process_call, "call_once", changed):
            result, trace = fixtures.exercise(self.work, self.calls, self.runtime)
        self.assertEqual((result["status"], result["reason"]), ("STOP", "process_payload_hash"))
        self.assertEqual(trace["invoked"], ["H"])
        self.assertEqual(trace["verified"], [])
        self.assertEqual(result["diagnostics"], {})

    def test_existing_folder_alone_prevents_reuse(self):
        self.work.mkdir()
        (self.work / "keep.txt").write_bytes(b"existing run data")
        invoke = Mock()
        result = once.run_once(self.calls, self.runtime, self.work, Mock(), Mock(), invoke)
        self.assertEqual((result["status"], result["reason"]), ("STOP", "repeated_start"))
        self.assertEqual([p.name for p in self.work.iterdir()], ["keep.txt"])
        invoke.assert_not_called()


if __name__ == "__main__":
    unittest.main()
