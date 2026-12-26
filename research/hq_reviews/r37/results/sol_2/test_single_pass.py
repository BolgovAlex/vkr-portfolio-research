"""Авторские проверки общего прохода и однократного транспорта"""

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r36.results.sol_2 import attempt
from research.hq_reviews.r37.results.sol_2 import fixtures, process_call, single_pass as batch


class SinglePassTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.work = self.root / "pass"
        self.prepared, self.runtime = fixtures.fixture(self.root / "files")

    def journal(self):
        return json.loads((self.work / "journal.json").read_bytes())

    def book(self, model):
        call = self.prepared[model]
        data = fixtures.payload(model)
        receipt = dict(job=call.job, status="PASS", scope=batch.SYNTHETIC,
                       files_sha256=batch._hashes({key: data[key] for key in batch.PROOFS[model]}))
        return batch.Book(call.slot, call.bound, receipt, data)

    def report(self, slot, bound, receipt, _):
        raw = fixtures.target(slot["model"])
        return dict(model=slot["model"], signal=batch.TEST, scope=batch.SYNTHETIC, authorization=batch.AUTH,
                    status="PASS", targets=raw, targets_sha256=attempt.digest(raw),
                    packet_lock_sha256=attempt.digest(bound.packet.lock))

    def test_complete_run_freezes_all_three_before_analysis(self):
        result, trace = fixtures.exercise(self.work, self.prepared, self.runtime)
        self.assertEqual((result["status"], result["submission"]), ("PASS", "STOP"))
        self.assertEqual(trace, dict.fromkeys(("invoked", "verified", "analyzed"), ["H", "B", "M"]))
        journal = self.journal()
        self.assertEqual(list(journal["frozen"]), ["H", "B", "M"])
        phases = [row["phase"] for row in journal["records"]]
        self.assertEqual(phases.count("FROZEN"), 1)
        self.assertLess(max(i for i, phase in enumerate(phases) if phase == "VERIFIED"), phases.index("FROZEN"))
        self.assertLess(phases.index("FROZEN"), phases.index("ANALYZED"))
        self.assertEqual(journal["remaining"], dict.fromkeys(attempt.MAXIMUM, 0))

    def test_output_hashes_include_all_valid_outputs_and_payload_is_filtered(self):
        result, _ = fixtures.exercise(self.work, self.prepared, self.runtime)
        self.assertEqual(result["status"], "PASS")
        journal = self.journal()
        for row in journal["records"]:
            model = row.get("model")
            if row["phase"] == "RETURNED":
                folder = "result" if model == "M" else "evidence"
                exact = {path.name: attempt.digest(path.read_bytes())
                         for path in (self.prepared[model].directory / folder).iterdir()}
                self.assertEqual(row["files_sha256"], {f"{folder}/{name}": pin for name, pin in exact.items()})
                self.assertIn(f"{folder}/targets.csv", row["files_sha256"])
                self.assertIn(f"{folder}/trace.txt", row["files_sha256"])
            if row["phase"] == "RECEIVED":
                self.assertEqual(set(row["payload_sha256"]), batch.PAYLOAD[model])
                self.assertEqual(list(row["receipt"]["files_sha256"]), sorted(batch.PROOFS[model]))
                self.assertNotIn("targets.csv", row["payload_sha256"])

    def test_last_book_refusal_keeps_verified_prefix_without_cash_diagnostic(self):
        result, trace = fixtures.exercise(self.work, self.prepared, self.runtime, "last_proof_refused")
        self.assertEqual((result["status"], result["reason"]), ("STOP", "test_last_proof_refused"))
        self.assertEqual(result["reports"]["M"]["step"], "CERTIFICATES")
        self.assertEqual(trace["verified"], ["H", "B", "M"])
        self.assertEqual(trace["analyzed"], [])
        self.assertEqual(result["diagnostics"], {})
        self.assertEqual(self.journal()["frozen"], {})
        retained = {path.stem: path.read_bytes() for path in (self.work / "verified").iterdir()}
        self.assertEqual(retained, {model: fixtures.target(model) for model in ("H", "B")})

    def test_interruption_keeps_reservation_and_repeat_preserves_journal(self):
        result, trace = fixtures.exercise(self.work, self.prepared, self.runtime, "interruption")
        self.assertEqual((result["status"], result["reason"], trace["invoked"]), ("STOP", "interrupted", ["H", "B"]))
        self.assertEqual(result["diagnostics"], {})
        self.assertEqual(result["reports"]["M"]["status"], "UNKNOWN")
        self.assertEqual(self.journal()["remaining"], dict(calls=1, kelly=0, markowitz=4, retries=0))
        self.assertFalse(any(row.get("model") == "B" and row["phase"] == "RETURNED"
                             for row in self.journal()["records"]))
        saved = (self.work / "journal.json").read_bytes()
        again, trace = fixtures.exercise(self.work, self.prepared, self.runtime)
        self.assertEqual((again["status"], again["reason"]), ("STOP", "repeated_start"))
        self.assertFalse(any(trace.values()))
        self.assertEqual((self.work / "journal.json").read_bytes(), saved)
        self.assertEqual((self.work / "verified/H.csv").read_bytes(), fixtures.target("H"))

    def test_other_failures_do_not_reach_next_book_or_analyze(self):
        for name in ("unprepared_file", "exit_failure", "runtime_missing", "incomplete_payload", "targets_disagree"):
            with self.subTest(case=name):
                prepared, runtime = fixtures.fixture(self.root / name / "files")
                work = self.root / name / "pass"
                result, trace = fixtures.exercise(work, prepared, runtime, name)
                status, reason, failed = fixtures.FAILURES[name]
                self.assertEqual((result["status"], result["reason"], failed), (status, reason, "B"))
                self.assertEqual(result["reports"]["M"]["status"], "UNKNOWN")
                self.assertNotIn("M", trace["invoked"])
                self.assertEqual(result["diagnostics"], {})
                self.assertEqual((work / "verified/H.csv").read_bytes(), fixtures.target("H"))
                self.assertFalse((work / "verified/B.csv").exists())

    def test_changed_verified_bytes_stop_at_freeze(self):
        analyze = Mock()

        def verify(slot, bound, receipt, data):
            if slot["model"] == "M":
                (self.work / "verified/H.csv").write_bytes(b"edited")
            return self.report(slot, bound, receipt, data)

        result = batch._pass(self.work, batch.SYNTHETIC, lambda model, _: self.book(model), verify, analyze)
        self.assertEqual((result["status"], result["step"], result["reason"]),
                         ("STOP", "FREEZE", "verified_table_changed"))
        self.assertEqual((self.journal()["frozen"], result["diagnostics"]), ({}, {}))
        analyze.assert_not_called()

    def test_forged_target_hash_and_extra_payload_are_refused(self):
        verify, analyze = Mock(), Mock()
        original = self.book("H")
        dirty = batch.Book(original.slot, original.bound, original.receipt, original.payload | {"targets.csv": b"copied"})
        result = batch._pass(self.work, batch.SYNTHETIC, lambda *_: dirty, verify, analyze)
        self.assertEqual(result["reason"], "payload_fields")
        verify.assert_not_called()
        analyze.assert_not_called()

        def bad_report(*args):
            return self.report(*args) | {"targets_sha256": "0" * 64}

        result = batch._pass(self.root / "other", batch.SYNTHETIC, lambda model, _: self.book(model), bad_report, analyze)
        self.assertEqual(result["reason"], "report_hashes")
        self.assertEqual(result["diagnostics"], {})
        analyze.assert_not_called()

    def test_rehashed_command_mutation_still_blocks_before_reservation(self):
        call = self.prepared["H"]
        call.description["command"].append("different")
        call.job["command_sha256"] = attempt.digest(attempt.encode(call.description))
        log = batch.Journal(self.work, batch.SYNTHETIC)
        invoke = Mock()
        with self.assertRaisesRegex(batch.Refusal, "prepared_binding_changed"):
            process_call.call_once(call, self.runtime, log, invoke)
        self.assertEqual(log.state["records"], [])
        invoke.assert_not_called()

    def test_runtime_mismatch_stops_before_reservation(self):
        call = self.prepared["H"]
        observed = process_call.Runtime(self.runtime.executable, self.runtime.snapshot | {"python": "OTHER"})
        log = batch.Journal(self.work, batch.SYNTHETIC)
        invoke = Mock()
        with self.assertRaisesRegex(batch.Refusal, "runtime_mismatch"):
            process_call.call_once(call, observed, log, invoke)
        self.assertEqual(log.state["records"], [])
        invoke.assert_not_called()

    def test_archive_or_preparation_has_no_process_budget(self):
        job = self.prepared["H"].job
        journal = batch.Journal(self.work, batch.ARCHIVE)
        with self.assertRaisesRegex(batch.Refusal, "process_budget_not_granted"):
            journal.reserve(job, ["TEST"])
        self.assertEqual(self.journal()["records"], [])
        with self.assertRaisesRegex(batch.Refusal, "journal_scope_not_admitted"):
            batch.Journal(self.root / "real", attempt.SCOPE)
        self.assertFalse((self.root / "real").exists())


if __name__ == "__main__":
    unittest.main()
