"""Авторские проверки подготовки, журнала и отсечки при первом отказе"""

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r36.results.sol_2 import attempt, cases, simulation


class AttemptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        attempt.verify_inputs(attempt.ROOT)
        cls.original = attempt.read_plan(attempt.ROOT)

    def test_locked_plan_order_and_empty_journal(self):
        plan = self.original
        self.assertEqual((plan["scope"], plan["authorization"], plan["available_searches"], plan["records"]),
                         ("PREPARATION_ONLY", "NOT_GRANTED", 0, []))
        jobs = plan["jobs"]
        self.assertEqual([(job["slot"], job["model"]) for job in jobs], [("7", "H"), ("8", "B"), ("9", "M")])
        with self.assertRaisesRegex(attempt.Refusal, "job_order_or_key"):
            attempt.validate_jobs(list(reversed(jobs)), attempt.SIGNAL)
        with self.assertRaisesRegex(attempt.Refusal, "job_hash_format"):
            attempt.validate_jobs([jobs[0] | {"command_sha256": jobs[0]["command_sha256"].upper()}, *jobs[1:]],
                                  attempt.SIGNAL)

    def test_command_is_checked_separately_from_packet_and_environment(self):
        root = attempt.ROOT
        job = self.original["jobs"][0]
        rows = attempt._csv(root, attempt.R36 / "inputs/workspaces.csv")
        files = attempt._prepared_files(rows, job)
        command = json.loads((root / attempt.COMMANDS).read_bytes())[job["slot"]]
        runtime = (root / attempt.ENVIRONMENT).read_bytes()
        attempt.check_command(job, command, files, runtime)
        wrong = command | {"command": [*command["command"], "other"]}
        with self.assertRaisesRegex(attempt.Refusal, "command_hash"):
            attempt.check_command(job, wrong, files, runtime)
        claimed = command | {"packet_lock_sha256": "0" * 64}
        with self.assertRaisesRegex(attempt.Refusal, "command_input_binding"):
            attempt.check_command(job | {"command_sha256": attempt.digest(attempt.encode(claimed))},
                                  claimed, files, runtime)
        with self.assertRaisesRegex(attempt.Refusal, "environment_contract"):
            attempt.check_command(job, command, files, runtime + b"\n")

    def test_real_plan_cannot_be_passed_to_simulator(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            journal = folder / "attempt.json"
            invoke = Mock()
            result = simulation.simulate(self.original, folder, journal, invoke, Mock())
            self.assertEqual((result["status"], result["reason"]), ("STOP", "requires_synthetic_plan"))
            altered = self.original | {"scope": "SYNTHETIC", "attempt_id": "TEST_real_jobs"}
            result = simulation.simulate(altered, folder, journal, invoke, Mock())
            self.assertEqual((result["status"], result["reason"]), ("STOP", "job_order_or_key"))
            self.assertFalse(journal.exists())
            invoke.assert_not_called()

    def test_synthetic_order_budget_and_common_receipts(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            journal = folder / "attempt.json"
            plan = cases.fixture(folder, self.original, "complete")
            result, calls, verified = cases.exercise(plan, folder, journal)
            self.assertEqual((result["status"], calls, verified), ("PASS", ["H", "B", "M"], ["H", "B", "M"]))
            stored = json.loads(journal.read_bytes())
            self.assertEqual(result, stored)
            self.assertEqual(list(stored["outcomes"]), ["H", "B", "M"])
            self.assertEqual(list(stored["receipts"]), ["H", "B", "M"])
            reserved = [row for row in result["records"] if row["phase"] == "RESERVED"]
            self.assertEqual([(r["remaining"]["calls"], r["remaining"]["kelly"], r["remaining"]["markowitz"])
                              for r in reserved], [(2, 4, 4), (1, 0, 4), (0, 0, 0)])
            self.assertEqual(plan["records"], [])
            self.assertEqual(self.original["records"], [])
            for job in plan["jobs"]:
                receipt = result["receipts"][job["model"]]
                self.assertEqual(receipt, dict(job=job, status="PASS", scope="SYNTHETIC",
                                               files_sha256={k: attempt.digest(v) for k, v in cases.evidence(job).items()}))

    def test_six_failures_leave_passed_prefix_and_unknown_next_book(self):
        with tempfile.TemporaryDirectory() as work:
            for name, reason in cases.FAILURES.items():
                with self.subTest(case=name):
                    folder = Path(work) / name
                    journal = folder / "attempt.json"
                    plan = cases.fixture(folder, self.original, name)
                    result, calls, verified = cases.exercise(plan, folder, journal, name)
                    self.assertEqual((result["status"], result["reason"]), ("STOP", reason))
                    self.assertEqual(calls, ["H"] if name == "changed_file" else ["H", "B"])
                    self.assertEqual(verified, ["H", "B"] if name == "proof_failure" else ["H"])
                    self.assertEqual(list(result["receipts"]), ["H"])
                    self.assertEqual(result["outcomes"]["M"], dict(status="UNKNOWN", reason="not_reached"))
                    self.assertEqual(result["remaining"]["markowitz"], 4)
                    self.assertEqual(result["remaining"]["calls"], 2 if name == "changed_file" else 1)
                    self.assertEqual(result, json.loads(journal.read_bytes()))
                    if name == "interruption":
                        self.assertFalse(any(row["slot"] == "8" and row["phase"] == "RETURNED"
                                             for row in result["records"]))

    def test_restart_after_nonzero_exit_keeps_the_same_journal(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            journal = folder / "attempt.json"
            plan = cases.fixture(folder, self.original, "restart")
            stopped, _, _ = cases.exercise(plan, folder, journal, "exit_failure")
            self.assertEqual(stopped["reason"], "process_exit_nonzero")
            saved = journal.read_bytes()
            again, calls, verified = cases.exercise(plan, folder, journal)
            self.assertEqual((again["status"], again["reason"], calls, verified),
                             ("STOP", "repeated_start", [], []))
            self.assertEqual(journal.read_bytes(), saved)

    def test_abrupt_interruption_keeps_reservation_and_refuses_a_second_start(self):
        class Cut(BaseException):
            pass

        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            journal = folder / "attempt.json"
            plan = cases.fixture(folder, self.original, "abrupt")
            calls = []

            def invoke(job, _):
                calls.append(job["model"])
                if job["model"] == "B":
                    raise Cut
                return dict(job=job, returncode=0, files=cases.evidence(job))

            with self.assertRaises(Cut):
                simulation.simulate(plan, folder, journal, invoke, Mock(return_value=True))
            saved = journal.read_bytes()
            state = json.loads(saved)
            self.assertEqual(calls, ["H", "B"])
            self.assertEqual((state["records"][-1]["phase"], state["records"][-1]["slot"]), ("RESERVED", "8"))
            self.assertEqual(state["remaining"]["calls"], 1)
            self.assertEqual(list(state["receipts"]), ["H"])
            self.assertEqual((state["outcomes"]["B"]["status"], state["outcomes"]["M"]["status"]),
                             ("UNKNOWN", "UNKNOWN"))
            retry = Mock()
            self.assertEqual(simulation.simulate(plan, folder, journal, retry, Mock())["reason"], "repeated_start")
            retry.assert_not_called()
            self.assertEqual(journal.read_bytes(), saved)

    def test_file_tampering_during_invocation_prevents_evidence_acceptance(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            journal = folder / "attempt.json"
            plan = cases.fixture(folder, self.original, "tamper")
            calls = []

            def invoke(job, workspace):
                calls.append(job["model"])
                if job["model"] == "B":
                    (workspace / "input/control.txt").write_bytes(b"tampered")
                return dict(job=job, returncode=0, files=cases.evidence(job))

            verify = Mock(return_value=True)
            result = simulation.simulate(plan, folder, journal, invoke, verify)
            self.assertEqual((result["status"], result["reason"], calls), ("STOP", "workspace_changed", ["H", "B"]))
            self.assertEqual(verify.call_count, 1)
            self.assertEqual(result["records"][-2]["phase"], "RETURNED")
            self.assertEqual(list(result["receipts"]), ["H"])

    def test_empty_proof_is_refused_before_verification(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            plan = cases.fixture(folder, self.original, "empty_proof")
            journal = folder / "attempt.json"
            verify = Mock()

            def invoke(job, _):
                return dict(job=job, returncode=0, files=cases.evidence(job) | {"proof.json": b""})

            result = simulation.simulate(plan, folder, journal, invoke, verify)
            self.assertEqual(result["reason"], "incomplete_evidence")
            self.assertEqual(result["receipts"], {})
            verify.assert_not_called()

    def test_wrong_checkout_returns_stop_before_writing(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            output = folder / "output"
            result = attempt.check(folder, output)
            self.assertEqual((result["status"], result["reason"], result["real_calls"]),
                             ("STOP", "root_outside_loaded_checkout", 0))
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
