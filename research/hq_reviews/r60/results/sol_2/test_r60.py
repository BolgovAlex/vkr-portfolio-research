from copy import deepcopy
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))

import adapter
from run import PROBES, known_gates, read_json, run
from synthetic_test import (
    END, MOCK_EVIDENCE, MOCK_INPUT, SALE, SECOND, START, FixtureData, FixtureSolver, opening_request, simulate,
)


class DecisionTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.work = self.root / "job"
        self.data = FixtureData("nominal")
        self.log = []

    def call(self, solver, execute, *, request=None, save=None, work=None):
        with patch.object(adapter, "bridge_module", lambda: solver):
            return adapter.process(request or opening_request(), self.data, work or self.work,
                                   execute, save or self.log.append)

    def test_ticket_receipt_evidence_and_reserve(self):
        request = opening_request()
        original = deepcopy(request)
        solver = FixtureSolver(log=self.log)
        result = self.call(solver, solver.execute, request=request)
        self.assertEqual(request, original)
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["targets"], {"SYN.A": {"shares": 200, "rule": "CELL"}})
        self.assertEqual(result["reserve_micro"], 21_006_300_000)
        self.assertEqual(result["marks_cents"], {"SYN.A": 10_000})
        self.assertEqual(self.data.input_accounts, [request["account"]])
        self.assertEqual(self.data.packet_accounts, [request["account"]])
        self.assertEqual(solver.roles, ["astra"])
        self.assertEqual([x[0] for x in solver.calls], ["stage", "verify"])
        self.assertEqual(len(solver.execute_calls), 1)
        ticket, receipt, verified, packet = self.log
        self.assertEqual([r["kind"] for r in self.log],
                         ["decision_ticket", "decision_receipt", "decision_verified", "decision_packet"])
        self.assertEqual(ticket["ticket"]["request_sha256"], adapter.digest(ticket["stage"]))
        self.assertEqual(ticket["ticket"]["decision_sha256"], adapter.digest(request))
        self.assertEqual(ticket["ticket"]["manifest_sha256"], adapter.digest(ticket["ticket"]["files"]))
        self.assertIn("plan.json", ticket["ticket"]["files"])
        for field in adapter.RECEIPT_FIELDS:
            self.assertEqual(receipt["receipt"][field], ticket["ticket"][field])
        self.assertEqual(verified["verification"]["evidence"], result["evidence"])
        self.assertEqual(packet["packet"], result)

    def test_routes_M_to_sol_1(self):
        solver = FixtureSolver(log=self.log)
        result = self.call(solver, solver.execute, request=opening_request(model="M"))
        self.assertEqual(result["status"], "OK")
        self.assertEqual(solver.roles, ["sol_1"])
        self.assertEqual(result["targets"]["SYN.C"]["shares"], 120)

    def test_absent_executor_stops_after_ticket(self):
        solver = FixtureSolver()
        result = self.call(solver, None)
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(result["issues"][0]["key"], f"nominal/H/{START}/execute")
        self.assertEqual([r["kind"] for r in self.log], ["decision_ticket", "decision_stop"])
        self.assertEqual([x[0] for x in solver.calls], ["stage"])
        self.assertEqual(self.data.packet_accounts, [])

    def test_wrong_path_or_date_receipt_and_failed_executor(self):
        for fault in ("wrong_path", "wrong_date", "wrong_cwd", "refused"):
            with self.subTest(fault=fault):
                result, solver = self.probe(fault)
                self.assertEqual(result["status"], "STOP")
                self.assertTrue(result["issues"][0]["key"].endswith(PROBES[fault][1]))
                self.assertEqual([x[0] for x in solver.calls], ["stage"])
        self.assertEqual(self.data.packet_accounts, [])

    def probe(self, fault):
        solver = FixtureSolver(fault)
        result = self.call(solver, solver.execute, work=self.root / fault)
        return result, solver

    def test_changed_or_removed_staged_file_fails_before_verifier(self):
        for fault in ("changed_task", "missing_task"):
            with self.subTest(fault=fault):
                result, solver = self.probe(fault)
                self.assertEqual(result["status"], "STOP")
                self.assertTrue(result["issues"][0]["key"].endswith(PROBES[fault][1]))
                self.assertEqual([x[0] for x in solver.calls], ["stage"])
                self.assertEqual(len(solver.execute_calls), 1)
        self.assertEqual(self.data.packet_accounts, [])

    def test_file_tampering_during_save_stops_before_executor(self):
        solver = FixtureSolver()

        def save(row):
            self.log.append(row)
            if row["kind"] == "decision_ticket":
                (self.work / MOCK_INPUT).write_text("substituted", encoding="utf-8")

        result = self.call(solver, solver.execute, save=save)
        self.assertEqual(result["status"], "STOP")
        self.assertTrue(result["issues"][0]["key"].endswith("/manifest/" + MOCK_INPUT))
        self.assertEqual(solver.execute_calls, [])
        self.assertEqual(self.data.packet_accounts, [])

    def test_incomplete_proofs_never_reach_portfolio(self):
        result, solver = self.probe("missing_proof")
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertTrue(result["issues"][0]["key"].endswith("/verify/representations"))
        self.assertEqual([x[0] for x in solver.calls], ["stage", "verify"])
        self.assertEqual(self.data.packet_accounts, [])

    def test_stray_file_from_stage_is_never_read(self):
        solver = FixtureSolver()
        original = solver.process

        def extra(request, work):
            result = original(request, work)
            (work / MOCK_EVIDENCE).write_text("stray", encoding="utf-8")
            return result

        solver.process = extra
        with patch.object(adapter, "file_hash", wraps=adapter.file_hash) as opened:
            result = self.call(solver, solver.execute)
        self.assertEqual(result["status"], "STOP")
        self.assertTrue(result["issues"][0]["key"].endswith("/manifest"))
        self.assertFalse(any(c.args[1] == MOCK_EVIDENCE for c in opened.call_args_list))
        self.assertEqual(solver.execute_calls, [])

    def test_tampered_evidence_rejected_after_verifier(self):
        solver = FixtureSolver()
        original = solver.process

        def substitute(request, work):
            result = original(request, work)
            if request["op"] == "verify":
                (work / MOCK_EVIDENCE).write_text("substituted", encoding="utf-8")
            return result

        solver.process = substitute
        result = self.call(solver, solver.execute)
        self.assertEqual(result["status"], "STOP")
        self.assertTrue(result["issues"][0]["key"].endswith("/verify/evidence/" + MOCK_EVIDENCE))
        self.assertEqual(self.data.packet_accounts, [])

    def test_existing_or_linked_work_never_starts_preparation(self):
        solver = FixtureSolver()
        self.assertEqual(self.call(solver, None)["status"], "STOP")
        result = self.call(solver, solver.execute)
        self.assertTrue(result["issues"][0]["key"].endswith("/work"))
        link = self.root / "dangling"
        link.symlink_to(self.root / "never-created")
        result = self.call(solver, solver.execute, work=link)
        self.assertTrue(result["issues"][0]["key"].endswith("/work"))
        self.assertEqual(len(self.data.input_accounts), 1)
        self.assertEqual(len(solver.calls), 1)
        self.assertEqual(solver.execute_calls, [])

    def test_failed_ticket_save_does_not_execute(self):
        solver = FixtureSolver()

        def save(row):
            if row["kind"] == "decision_ticket":
                raise OSError("Искусственная ошибка журнала")
            self.log.append(row)

        result = self.call(solver, solver.execute, save=save)
        self.assertEqual(result["status"], "STOP")
        self.assertTrue(result["issues"][0]["key"].endswith("/save"))
        self.assertEqual(self.log[0]["kind"], "decision_stop")
        self.assertEqual(solver.execute_calls, [])

    def test_source_refusal_keeps_exact_issues(self):
        bridge = adapter.bridge_module()
        raw = {"status": "UNKNOWN", "issues": [
            {"key": "SYN.A/mark", "reason": "Сохраненная причина источника"},
            {"key": "SYN.A/base", "reason": "Сохраненная причина базы"},
        ]}

        def inputs(account):
            raise bridge.Refusal(raw)

        self.data.inputs = inputs
        solver = FixtureSolver()
        result = self.call(solver, solver.execute)
        self.assertEqual(result, raw)
        self.assertEqual(self.log[0]["source"], raw)
        self.assertEqual(solver.calls, [])

    def test_rejects_foreign_data_and_substituted_account_preparation(self):
        solver = FixtureSolver()
        self.data.path = "zero"
        wrong = self.call(solver, solver.execute)
        self.assertTrue(wrong["issues"][0]["key"].endswith("/path"))
        self.assertEqual(self.data.input_accounts, [])

        self.data.path = "nominal"
        original = self.data.inputs

        def stale(account):
            stage = original(account)
            stage["state"]["settled_usd"] = "79994"
            return stage

        self.data.inputs = stale
        wrong = self.call(solver, solver.execute, work=self.root / "stale")
        self.assertTrue(wrong["issues"][0]["key"].endswith("/state/settled_usd"))
        self.assertEqual(solver.calls, [])


class WalkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        bridge = adapter.bridge_module()
        cls.walk = staticmethod(bridge.load("sol_2").walk)
        cls.advance = staticmethod(bridge.u.load("sol_2"))

    def test_independent_paths_and_own_changed_second_account(self):
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            zero, rz, dz, sz = simulate(root / "zero", "zero", self.walk, self.advance)
            self.assertFalse((root / "nominal").exists())
            nominal, rn, dn, sn = simulate(root / "nominal", "nominal", self.walk, self.advance)
            self.assertEqual(zero["accounts"], nominal["accounts"])
            self.assertEqual(zero["last_common"], END)
            for path, data, solver, log in (("zero", dz, sz, rz), ("nominal", dn, sn, rn)):
                self.assertEqual(data.input_accounts, data.packet_accounts)
                self.assertEqual(len(solver.execute_calls), 6)
                issue = [a for a in data.input_accounts if a["model"] == "H" and a["date"] == SECOND][0]
                self.assertEqual((issue["cash_micro"], issue["stock"], issue["nav_micro"]),
                                 (79_994_000_000, {"SYN.A": 200}, 104_994_000_000))
                packet = next(r["packet"] for r in log
                              if r["kind"] == "decision_packet" and r["model"] == "H" and r["date"] == SECOND)
                self.assertEqual(packet["targets"]["SYN.A"]["shares"], 134)
                self.assertTrue(all(t["path"] == path for t in solver.execute_calls))
            self.assertNotEqual(sn.execute_calls[0]["task_id"], sz.execute_calls[0]["task_id"])
            self.assertNotEqual(sn.execute_calls[0]["cwd"], sz.execute_calls[0]["cwd"])

    def test_second_decision_refusal_prevents_session(self):
        with TemporaryDirectory() as temp:
            path = Path(temp).resolve() / "stopped"
            result, log, data, solver = simulate(path, "nominal", self.walk, self.advance, fault="second_decision_stop")
            self.assertEqual((result["status"], result["last_common"]), ("STOP", SECOND))
            self.assertEqual(result["issues"][0]["key"], "SYNTHETIC/receipt/budget")
            self.assertFalse(any(when == SALE for _, when in data.session_calls))
            self.assertEqual((solver.execute_calls[-1]["model"], solver.execute_calls[-1]["date"]), ("B", SECOND))
            self.assertEqual(log[-1]["kind"], "stop")

    def test_mid_day_known_H_does_not_advance_last_common(self):
        with TemporaryDirectory() as temp:
            path = Path(temp).resolve() / "partial"
            result, log, data, _ = simulate(path, "nominal", self.walk, self.advance, fault="mid_day")
            self.assertEqual((result["status"], result["last_common"]), ("UNKNOWN", SECOND))
            self.assertEqual(data.session_calls[-2:], [("H", SALE), ("B", SALE)])
            self.assertEqual(set(result["partial_accounts"]), {"H"})
            self.assertEqual(result["partial_accounts"]["H"]["nav_micro"], 104_791_544_800)
            self.assertEqual({a["date"] for a in result["accounts"].values()}, {SECOND})
            self.assertEqual(log[-1]["issues"][0]["key"], f"nominal/B/{SALE}/market/SYN.A")

    def test_real_gate_uses_both_packagers_and_keeps_M_plan(self):
        with TemporaryDirectory() as temp:
            gate = known_gates(ROOT, Path(temp).resolve(), adapter.bridge_module())
            self.assertEqual([row["request"]["model"] for row in gate], ["H", "B", "M"])
            for row in gate:
                self.assertEqual(row["result"]["status"], "STOP")
                self.assertEqual(row["ticket"]["representations"], list(adapter.REPRESENTATIONS))
                self.assertIn("plan.json", row["ticket"]["files"])
                self.assertTrue(row["result"]["issues"][0]["key"].endswith("/execute"))


class ReplayTests(unittest.TestCase):
    def test_byte_replay_and_unknown_missing_pin(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            out = root / "replay"
            self.assertEqual(run(ROOT, out), 0)
            saved = HERE / "output"
            self.assertEqual({f.name: f.read_bytes() for f in out.iterdir()},
                             {f.name: f.read_bytes() for f in saved.iterdir()})
            report = read_json(out / "status.json")
            self.assertEqual(report["solver_invocations"], 0)
            self.assertEqual(report["annual_slots"], {"authorization": "NOT_GRANTED", "used": 0, "total": 72})
            self.assertEqual(run(root, root / "missing"), 2)
            self.assertEqual(read_json(root / "missing/status.json")["status"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main(verbosity=2)
