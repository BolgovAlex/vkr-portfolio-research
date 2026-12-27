"""Авторские проверки без импорта поиска, запуска команды или подбора грани"""
import ast
import importlib.util
import sys
import tempfile
import unittest
from copy import deepcopy
from fractions import Fraction as Q
from pathlib import Path


HERE = Path(__file__).resolve().parent
HQ = HERE.parents[2]
spec = importlib.util.spec_from_file_location("r59_astra_test_run", HERE / "run.py")
if spec is None or spec.loader is None:
    raise ImportError("R59 run")
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)
adapter = run.load_adapter()
K = adapter.kernel
C = K.common
EXIT = "TEST.EXIT"
DAY = "2020-03-31"


def synthetic() -> dict:
    # Только искусственные данные, положительные первые восемь, остальные отрицательные
    def d(i, day):
        return f"{2015+i//12}-{1+i%12:02}-{day:02}"

    ids = [f"TEST.{i:02}" for i in range(16)]
    spans = [[d(i, 1), d(i, 2), d(i+1, 2)] for i in range(60)]
    q = [[.1, .15, .2]]*8 + [[-.2, -.15, -.1]]*8
    doc = dict(signal=DAY, ids=ids, weight="1/60", forecasts=dict(history=q),
               intervals=spans, training_dates=[spans[0][0], spans[-1][0]], last_train_exit=spans[-1][2],
               ranks=[[((i+j) % 60+.5)/60 for j in range(16)] for i in range(60)])
    mats = K.scenarios.matrices(("H", DAY), doc)
    quotes, holdings = [], []
    for sid in ids+[EXIT]:
        price = "100" if sid == EXIT else "10"
        n = int(sid in (ids[-1], EXIT))
        holdings.append(dict(model="H", signal=DAY, security_id=sid, held_shares=str(n), mark_usd=price))
        quotes.append(dict(signal=DAY, security_id=sid, active=str(int(sid != EXIT)),
                           signal_at_utc=DAY+"T23:00:00+00:00", next_session="2020-04-01", mark_usd=price))
    return dict(model="H", date=DAY, op="stage", forecast=doc, quotes=quotes, holdings=holdings,
                matrix_sha256={k: v["sha256"] for k, v in mats.items()},
                state=dict(model="H", signal=DAY, nav_usd="1000", settled_usd="890",
                           unsettled_usd="0", rights_usd="0"))


def stamp(out):
    status = run.get(out / "status.json")
    status["files"] = {p.name: run.sha(p) for p in out.iterdir() if p.name != "status.json"}
    (out / "status.json").write_bytes(C.encode(status))


def fixture(task, folder, pin):
    """Ручной пример формата TEST, без запуска. Грань задана, журнал условный"""
    assert task.ids[0] == "TEST.00"
    out = folder / "out"
    out.mkdir()
    data, certs = [], {}
    for mode in C.MODES:
        mat = task.matrices[mode[0]]
        R, c, e = K.scenarios.problem(task.ids, task.positions, task.nav, mat["rows"], mode[1])
        candidate = dict(interp=mode[0], current=mode[1], matrix_sha256=mat["sha256"],
                         face=["cap+"]*8 + ["zero"]*8, center=[], inverse=[], residuals=[],
                         primal=[".0999727065504278973"]*8 + ["1e-20"]*8,
                         auxiliary=[".0999727065504278973"]*8 + ["1e-20"]*7 + [".01"],
                         levels=[dict(k=i, trials=[], checks=1, decrement2="0") for i in range(3, 23)])
        data.append(candidate)
        certs[mode] = K.proof.certify(task.key+mode, task.ids, R, c, e, candidate, mat["sha256"])
    targets = K.proof.targets(task.key, task.ids, task.positions, task.nav, certs)
    (out / "targets.csv").write_bytes(C.table(C.TARGET, targets))
    status = dict(key=task.key, status="PASS", errors=[], proofs=4, searches=4,
                  representations=[dict(key=task.key+mode, status="PASS") for mode in C.MODES])
    for name, value in (("source", K.task.source_record(task, pin)), ("candidate", data),
                        ("proof", list(certs.values())), ("status", status)):
        (out / (name+".json")).write_bytes(C.encode(value))
    stamp(out)


class Base(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def rejected(self, reply, status="STOP"):
        self.assertEqual(reply["status"], status)
        self.assertTrue(reply["issues"])
        self.assertFalse({"targets", "argv"} & reply.keys())
        for err in reply["issues"]:
            for name in ("key", "reason"):
                self.assertIsInstance(err[name], str)
                self.assertTrue(err[name])


class Workspace(Base):
    def test_six_kit_tasks(self):
        for i, file in enumerate(sorted((HQ/"r59/kit").glob("[HB]_*.json"))):
            req = run.get(file)
            before = deepcopy(req)
            folder = self.root / str(i)
            reply = adapter.process(req, folder)
            self.assertEqual(reply["status"], "OK")
            self.assertEqual(reply["cwd"], ".")
            self.assertEqual(reply["argv"][:-1], ["-I", "-B", "-S", "solve.py"])
            self.assertEqual(reply["argv"][-1], reply["files"]["plan.json"])
            self.assertEqual({p.relative_to(folder).as_posix(): run.sha(p)
                              for p in folder.rglob("*") if p.is_file()}, reply["files"])
            self.assertNotIn(str(HERE).encode(), C.encode(reply))
            for p in folder.rglob("*.py"):
                compile(p.read_bytes(), p.name, "exec")
            readback = K.task.read_task(folder, reply["argv"][-1])
            self.assertEqual(readback.nav, Q(req["state"]["nav_usd"]))
            self.assertEqual(readback.source["request_sha256"], C.digest(C.encode(req)))
            self.assertEqual(req, before)
            self.rejected(adapter.process(dict(req, op="verify"), folder))
            self.rejected(adapter.process(req, folder))
            req["state"] = dict(reversed(list(req["state"].items())))
            for item in req["quotes"] + req["holdings"]:
                copy = dict(reversed(list(item.items())))
                item.clear()
                item.update(copy)
            self.assertEqual(adapter.process(req, self.root / ("b"+str(i))), reply)
        self.assertEqual(len(list(self.root.iterdir())), 12)

    def test_reject_bad_inputs_before_write(self):
        for name, index, field, value in (
            ("state", None, "nav_usd", "1001"), ("state", None, "nav_usd", "1000.0000001"),
            ("state", None, "model", "B"), ("quotes", 0, "next_session", "2020-04-02"),
            ("quotes", 0, "signal_at_utc", "2020-04-01T23:00:00+00:00"),
            ("holdings", 0, "held_shares", True), ("holdings", 1, "mark_usd", "0"),
            ("holdings", -1, "held_shares", "0"), ("quotes", -1, "active", "1"),
            ("holdings", -1, "security_id", "TEST.01"), ("forecast", None, "last_train_exit", DAY),
            ("matrix_sha256", None, "once", "0"*64)):
            with self.subTest(field=field):
                req = synthetic()
                (req[name] if index is None else req[name][index])[field] = value
                self.rejected(adapter.process(req, self.root/"invalid"))
        for changes in (dict(model="M"), dict(date="2021-01-01"), dict(op="solve"), dict(future=[])):
            self.rejected(adapter.process(dict(synthetic(), **changes), self.root/"invalid"))
        for field in ("holdings", "quotes"):
            req = synthetic()
            req[field].pop()
            self.rejected(adapter.process(req, self.root/"invalid"))
        req = synthetic()
        req["forecast"]["ranks"][0][0] = req["forecast"]["ranks"][2][0]
        self.rejected(adapter.process(req, self.root/"invalid"))
        self.assertFalse((self.root/"invalid").exists())

    def test_static_funding_limits(self):
        floor = Q(run.get(HQ/"r58/results/astra/output/status.json")["least_bound"]["gross_no_fee"])
        for model, sales in (("H", Q("14332.95")), ("B", Q("15547.23"))):
            req = run.get(HQ / "r59/kit" / f"{model}_{DAY}.json")
            task, _ = K.task.pack(req, adapter.NEXT[DAY])
            mat = task.matrices["once"]["rows"]
            R, c, e = K.scenarios.problem(task.ids, task.positions, task.nav, mat, "exact")
            result = run.limits(task, "exact", e, c, floor, C)
            self.assertEqual(e*task.nav, sales)
            self.assertEqual(result["fee_usd_equivalent"], sales*Q(3, 10000))
            self.assertEqual(sum(c, e), 1 - sum(Q(req["state"][name]) for name in
                             ("rights_usd", "unsettled_usd", "settled_usd"))/task.nav)
            bound = result["remaining_account"] + e
            self.assertEqual(bound, sum(c, e) + C.V*(1-C.FEE*bound))
            self.assertLess(result["remaining_account"], result["remaining_global"])
            self.assertLess(result["remaining_global"], result["active_strict_threshold"])
            self.assertEqual(floor-C.FEE*(result["active_strict_threshold"]+e), 0)
            self.assertGreater(run.interior(R, c, e, C)["min_start_gross"], 0)

    def test_preflight_pins(self):
        for name in ("input/state.csv", "input/marks.csv", "input/forecast.json",
                     "kelly/search.py", "plan.json"):
            d = self.root / name.replace("/", "-")
            reply = adapter.process(synthetic(), d)
            (d / name).write_bytes((d / name).read_bytes() + b"\n")
            with self.assertRaises(C.Reject):
                K.task.read_task(d, reply["argv"][-1])
        link = self.root/"link"
        link.symlink_to(self.root, target_is_directory=True)
        self.rejected(adapter.process(synthetic(), link))

    def test_no_search_on_verification_path(self):
        self.assertNotIn(K.__name__+".search", sys.modules)
        for name in ("common", "proof", "task", "scenarios", "verify"):
            code = ast.parse((HERE / "kelly" / (name+".py")).read_bytes())
            for node in ast.walk(code):
                if isinstance(node, ast.ImportFrom):
                    self.assertNotIn(node.module, ("search", "solve"))
        driver = ast.parse((HERE / "solve.py").read_bytes())
        calls = [node for node in ast.walk(driver) if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Name) and node.func.id == "search"]
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(C.MODES), 4)


class Evidence(Base):
    def setUp(self):
        super().setUp()
        self.req = synthetic()
        self.work = self.root / "work"
        self.out = self.work / "out"
        reply = adapter.process(self.req, self.work)
        pin = reply["argv"][-1]
        task = K.task.read_task(self.work, pin)
        fixture(task, self.work, pin)
        self.req["op"] = "verify"

    def verify(self):
        return adapter.process(self.req, self.work)

    def test_given_synthetic_certificate(self):
        before = deepcopy(self.req)
        reply = self.verify()
        self.assertEqual(reply["status"], "OK", reply.get("issues"))
        self.assertEqual(reply["searches"], 4)
        self.assertEqual(len(reply["targets"]), 17)
        self.assertEqual(reply["targets"][EXIT], dict(rule="CELL", shares=0))
        self.assertEqual(reply["targets"]["TEST.00"], dict(rule="CELL", shares=9))
        self.assertEqual(len(reply["evidence"]), 5)
        for p, sha in reply["evidence"].items():
            self.assertEqual(run.sha(self.work / p), sha)
        self.assertEqual(before, self.req)
        self.assertNotIn(K.__name__+".search", sys.modules)

    def test_substitute_account(self):
        self.req["state"].update(settled_usd="880", rights_usd="10")
        self.rejected(self.verify())

    def test_changed_proof_even_after_rehash(self):
        for field, value in (("c", ["0"]*16), ("e", "0"), ("T", "0"), ("rank_pivots", []),
                             ("matrix_sha256", "0"*64), ("gross_min", "2")):
            path = self.out / "proof.json"
            original = path.read_bytes()
            data = run.get(path)
            data[1][field] = value
            path.write_bytes(C.encode(data))
            stamp(self.out)
            with self.subTest(field=field):
                self.rejected(self.verify())
            path.write_bytes(original)

    def test_missing_or_duplicate_mode_and_budget(self):
        path = self.out / "candidate.json"
        original = run.get(path)
        for change in ("drop", "duplicate", "point", "limit"):
            data = deepcopy(original)
            if change == "drop":
                data.pop()
            elif change == "duplicate":
                data[3] = data[0]
            elif change == "point":
                data[1]["primal"][0] = "0.02"
            else:
                data[0]["levels"][0]["checks"] = 81
            path.write_bytes(C.encode(data))
            stamp(self.out)
            self.rejected(self.verify())

    def test_exit_row_and_integer_change(self):
        path = self.out / "targets.csv"
        original = run.read(path)
        for change in ("drop", "positive", "replace", "duplicate", "wrong_cell"):
            data = deepcopy(original)
            if change == "drop":
                data.pop()
            elif change == "positive":
                data[-1]["target_shares"] = "1"
            elif change == "replace":
                data[-1]["security_id"] = "TEST.00"
            elif change == "duplicate":
                data.append(data[-1])
            else:
                data[0]["target_shares"] = "10"
            path.write_bytes(C.table(C.TARGET, data))
            stamp(self.out)
            self.rejected(self.verify())

    def test_untrusted_files(self):
        path = self.work / "kelly/search.py"
        path.write_text("raise RuntimeError('untrusted')\n")
        self.rejected(self.verify())
        path.unlink()
        path.symlink_to(HERE / "kelly/search.py")
        self.rejected(self.verify())

    def test_unknown_stays_unknown(self):
        (self.out / "targets.csv").unlink()
        status = run.get(self.out / "status.json")
        status.update(status="UNKNOWN", errors=[dict(key=["H", DAY, "TEST.EXIT"], status="UNKNOWN",
                                                   reason="synthetic unproved cell")])
        (self.out / "status.json").write_bytes(C.encode(status))
        stamp(self.out)
        self.rejected(self.verify(), "UNKNOWN")


class Cells(unittest.TestCase):
    def test_contraction_and_positive_gross(self):
        matrix = [[Q(1, 2), -Q(1, 2)], [-Q(1, 2), Q(1, 2)]]*30
        def check(capital, inverse):
            return K.proof.contract(("TEST",), matrix, capital, [Q(1, 20)]*2, [0], 1, [[inverse]])
        gross, stats = check(Q(1), "1")
        self.assertEqual(len(gross), 60)
        self.assertLess(stats["lip_upper"], 1)
        self.assertGreater(stats["inclusion_slack"], 0)
        with self.assertRaises(C.Reject):
            check(Q(1), "0")
        with self.assertRaises(C.Reject):
            check(Q(0), "1")

    def test_strict_hold(self):
        records = {}
        for mode in C.MODES:
            w = Q(1, 10) if mode[1] == "exact" else Q(.1)
            records[mode] = dict(face="hold", bounds=[w, w], hold_margin=Q(1, 100000))
        def cell():
            return K.proof.cell(("TEST",), 1, Q(10), Q(100), records)
        self.assertEqual(cell(), ("HOLD", 1))
        records[C.MODES[0]]["hold_margin"] = 0
        with self.assertRaises(C.Reject):
            cell()
        records[C.MODES[0]]["face"] = "buy"
        with self.assertRaises(C.Reject):
            cell()

    def test_upper_cell_edge(self):
        lo, hi = Q(1, 10), Q(1, 5)
        values: dict = {mode: dict(face="buy", bounds=[lo, hi-Q(1, 10**60)]) for mode in C.MODES}
        def cell():
            return K.proof.cell(("TEST",), 0, Q(10), Q(100), values)
        self.assertEqual(cell(), ("CELL", 1))
        values[C.MODES[-1]]["bounds"][1] = hi
        with self.assertRaises(C.Reject):
            cell()
        values.pop(C.MODES[-1])
        with self.assertRaises(C.Reject):
            cell()


if __name__ == "__main__":
    unittest.main(verbosity=2)
