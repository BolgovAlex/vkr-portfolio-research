"""Авторские проверки без исполнения команды, барьера или уточнения"""

import ast
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import adapter
import examples as E
from examples import C, K, Q
import run


class Proof(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = {n: E.staged(n) for n in ("mixed", "sales", "eight", "inactive")}

    def test_exact_absolute_budget(self):
        for _, _, task, records in self.data.values():
            self.assertEqual(list(records), list(C.MODES))
            for mode, (_, p) in records.items():
                self.assertEqual(p["matrix_sha256"], task.matrices[mode[0]]["sha256"])
                _, c, e = K.scenarios.problem(task.ids, task.positions, task.nav,
                                             task.matrices[mode[0]]["rows"], mode[1])
                a = sum(p["A"])/2
                x = [sum(b)/2 for b in p["x"]]
                self.assertEqual(a + C.FEE*(e+sum(abs(v-t) for v, t in zip(x,c))), 1)
                self.assertEqual(p["rank"] + p["dimension"], 17)
                self.assertEqual(len(p["rank_pivots"]), 16)
                self.assertGreater(p["gross_min"], 0)
                self.assertEqual(p["c"], c)
                self.assertEqual(p["e"], e)

    def test_mixed_kink_and_lots(self):
        _, _, task, records = self.data["mixed"]
        lots = E.targets(task, records)
        self.assertEqual([r["target_shares"] for r in lots], [104854]*7 + [52427]*2 + [0]*8)
        self.assertEqual(lots[0]["rule_status"], "HOLD")
        self.assertEqual(lots[-1]["security_id"], E.EXIT)
        self.assertEqual(lots[-1]["rule_status"], "CELL")
        for _, p in records.values():
            self.assertEqual(p["T"]*task.nav, 120000)
            self.assertEqual(p["A"][0]*task.nav, 1048540)
            self.assertEqual((p["dimension"], p["columns"], p["radius"]), (0, (), 0))
            self.assertEqual(p["face"][7:9], ["buy", "sell"])
            self.assertEqual(p["face"][:2], ["cap_hold", "cap-"])
            self.assertGreater(p["hold_margin"][0], 0)
            self.assertGreater(p["beta"][0][0], 0)

    def test_sales_no_anchor(self):
        _, _, task, records = self.data["sales"]
        lots = E.targets(task, records)
        self.assertEqual([r["target_shares"] for r in lots][6:10], [72086]*2+[32768]*2)
        for _, p in records.values():
            self.assertEqual((p["dimension"], p["free"]), (1, [8]))
            self.assertNotIn("buy", p["face"])
            self.assertLess(p["lip_upper"], Q(1,10**28))
            self.assertGreater(p["inclusion_slack"], 0)
            self.assertEqual(p["columns"][0][0], 0)
            self.assertEqual(p["x"][6][1]-p["x"][6][0], Q(2,10**24))

    def test_redundant_and_inactive_total(self):
        for _, p in self.data["eight"][3].values():
            self.assertEqual(p["dependent"], ["total"])
            self.assertEqual((p["dimension"], p["rank"]), (0,17))
            self.assertGreater(p["lambda"][0], 0)
        for _, p in self.data["inactive"][3].values():
            self.assertFalse(p["total"])
            self.assertEqual(p["lambda"], (0,0))
            self.assertLess(sum(b[1] for b in p["x"]), C.V*p["A"][0])

    def test_lot_boundary(self):
        _, _, task, records = E.staged("sales", nav=Q(6398464))
        for _, p in records.values():
            a, b = p["x"][6]
            self.assertLess(a*task.nav, 439877)
            self.assertGreater(b*task.nav, 439877)
        with self.assertRaises(C.Reject) as err:
            E.targets(task, records)
        self.assertEqual((err.exception.body["status"], err.exception.body["reason"]),
                         ("UNKNOWN", "no common share cell"))

    def test_distinct_representations(self):
        _, _, task, records = self.data["inactive"]
        keys = {(p["matrix_sha256"], p["c"][2], p["A"][0]) for _, p in records.values()}
        self.assertEqual(len(keys), 4)
        self.assertEqual(len({p["A"][0] for _, p in records.values()}), 2)
        hold = E.targets(task, records)[2]
        self.assertEqual((hold["rule_status"], hold["target_shares"]), ("HOLD", 31251))

    def test_direction_changes_capital(self):
        d = E.moving_capital()
        p = d["proof"]
        self.assertEqual(d["capital_per_buy"], -Q(30,50009))
        self.assertLess(p["A"][0], p["A"][1])
        self.assertLess(p["lip_upper"], 1)
        self.assertGreater(p["inclusion_slack"], 0)
        self.assertEqual(d["lots"], "UNKNOWN")

    def test_inconsistent_and_dependent(self):
        with self.assertRaisesRegex(C.Reject, "inconsistent equalities"):
            K.geometry.build(("test",), ["cap_hold"]+["zero"]*15, False,
                             [C.U]+[Q()]*15, Q(1,100))
        x = K.geometry.reduce_rows([("a",(1,1),2), ("b",(3,3),6)], 2)
        self.assertEqual(x.dependent, ("b",))
        self.assertEqual(x.lift((Q(1),)), (1,1))

    def test_singular_projection_rejected(self):
        matrix = [[Q(0)]*16 for _ in range(60)]
        with self.assertRaisesRegex(C.Reject, "unproved rank"):
            K.proof.rank(matrix, ("rank",))

    def test_contraction_required(self):
        _, _, task, records = self.data["sales"]
        mode = C.MODES[0]
        matrix = task.matrices[mode[0]]
        r, c, e = K.scenarios.problem(task.ids, task.positions, task.nav, matrix["rows"], mode[1])
        for bad in (dict(inverse=[["0"]]), dict(center=["7/100"])):
            candidate = {**records[mode][0], **bad}
            with self.assertRaises(C.Reject) as err:
                K.proof.certify(task.key+mode, task.ids, r, c, e, candidate, matrix["sha256"])
            self.assertEqual(err.exception.body["status"], "UNKNOWN")
            self.assertIn("contraction", err.exception.body["reason"])

    def test_tampering(self):
        _, _, task, records = self.data["mixed"]
        problems = E.refusals(task, records, E.targets(task, records))
        self.assertEqual({row["test"] for row in problems if row["status"] == "STOP"},
                         {"lot","bound","side","capital","dimension","digest","multiplier"})
        self.assertEqual([(r["test"],r["status"]) for r in problems if r["status"] != "STOP"],
                         [("three_modes","UNKNOWN")])

    def test_stationarity_identity_not_just_overlap(self):
        _, _, task, records = self.data["mixed"]
        p = deepcopy(records[C.MODES[0]][1])
        p["dual_forms"]["cap/2"] = (Q(1,10**90), *p["dual_forms"]["cap/2"][1:])
        with self.assertRaisesRegex(C.Reject, "stationarity"):
            K.verify.audit_face(task.key, p, p["c"], p["e"])

    def test_correlated_constraints(self):
        p = deepcopy(E.moving_capital()["proof"])
        col = list(p["columns"][0])
        col[0] *= -1
        p["columns"] = [col]
        with self.assertRaisesRegex(C.Reject, "absolute derivative"):
            K.verify.audit_face(("test",), p, p["c"], p["e"])

    def test_strict_hold_is_mandatory(self):
        _, _, task, records = self.data["mixed"]
        bad = deepcopy(records)
        bad[C.MODES[-1]][1]["hold_margin"][0] = 0
        with self.assertRaisesRegex(C.Reject, "strict kink"):
            E.targets(task, bad)

    def test_inconsistent_exit_binding_and_faces(self):
        _, _, task, records = self.data["mixed"]
        swapped = deepcopy(records)
        swapped[C.MODES[-1]][1]["e"] = Q()
        with self.assertRaisesRegex(C.Reject, "lot binding"):
            E.targets(task, swapped)
        swapped = deepcopy(records)
        swapped[C.MODES[-1]][1]["face"][0] = "hold"
        with self.assertRaisesRegex(C.Reject, "conflicting faces"):
            E.targets(task, swapped)

    def test_analytical_claim_cannot_replace_trace(self):
        _, _, task, records = self.data["sales"]
        with self.assertRaisesRegex(C.Reject, "missing candidate field"):
            K.verify.verify_math(task, [v[0] for v in records.values()], [v[1] for v in records.values()])


class Portable(unittest.TestCase):
    def test_manifest_and_syntax(self):
        adapter.check_program({})
        run.verify_inputs(HERE.parents[4])
        for f in (*K.task.PROGRAM, "kelly/verify.py", "adapter.py"):
            code = (HERE / f).read_text()
            compile(ast.parse(code), f, "exec")
        self.assertNotIn(K.__name__+".search", sys.modules)

    def test_clean_copy_both_models(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)/"standalone"
            root.mkdir()
            for f in (*K.task.PROGRAM, "kelly/verify.py", "adapter.py", "program.sha256"):
                (root/f).parent.mkdir(exist_ok=True)
                shutil.copyfile(HERE/f, root/f)
            spec = importlib.util.spec_from_file_location("copy66", root/"adapter.py")
            assert spec and spec.loader
            copy = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(copy)
            for model in ("H","B"):
                req = E.request("mixed", model)
                original = deepcopy(req)
                work = Path(tmp)/model
                plan = copy.process(req, work)
                self.assertEqual(req, original)
                self.assertEqual(plan["cwd"], ".")
                self.assertEqual(plan["argv"], ["-I","-B","-S","solve.py",plan["files"]["plan.json"]])
                self.assertEqual(set(plan["files"]), {*K.task.PROGRAM, *K.task.INPUT, "plan.json"})
                self.assertIn("kelly/geometry.py", plan["files"])
                self.assertEqual(copy.process(req, work)["status"], "STOP")
                answer = copy.process(dict(req, op="verify"), work)
                self.assertEqual((answer["status"], answer["issues"][0]["reason"]), ("STOP","NO_EXECUTION"))
                self.assertNotIn(copy.kernel.__name__+".search", sys.modules)
            (root/"kelly/geometry.py").write_text("# подмена")
            self.assertEqual(copy.process(E.request("mixed"), Path(tmp)/"bad")["status"], "STOP")
            with self.assertRaisesRegex(ImportError, "geometry.py"):
                spec.loader.exec_module(importlib.util.module_from_spec(spec))

    def test_work_and_plan_binding(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)/"work"
            plan = adapter.process(E.request("mixed"), work)
            pin = plan["files"]["plan.json"]
            (work/"kelly/geometry.py").write_bytes(b"")
            with self.assertRaisesRegex(C.Reject, "file digest"):
                K.task.read_task(work, pin)
            (work/"extra").write_bytes(b"")
            with self.assertRaisesRegex(C.Reject, "unexpected entry"):
                K.task.read_task(work, pin)

    def test_request_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            w = Path(tmp)/"work"
            req = E.request("mixed")
            req["matrix_sha256"]["once"] = "0"*64
            self.assertEqual(adapter.process(req,w)["status"], "STOP")
            del req["forecast"]
            self.assertEqual(adapter.process(req,w)["status"], "UNKNOWN")
            self.assertFalse(w.exists())

    def test_deterministic_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"out"
            self.assertEqual(run.main(HERE.parents[4], path), 0)
            data = json.loads((path/"summary.json").read_text())
            self.assertEqual(data["results"], {"OK":4, "STOP":1, "UNKNOWN":2})
            self.assertEqual((data["targets"],data["continuous_modes"]), (68,20))
            for line in (path/"sha256.txt").read_text().splitlines():
                digest, name = line.split("  ")
                self.assertEqual(run.sha(path/name), digest)
            self.assertNotIn(K.__name__+".search", sys.modules)


if __name__ == "__main__":
    unittest.main()
