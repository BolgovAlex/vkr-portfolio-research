"""Авторские проверки без импорта поиска, численного шага или рыночного расчета"""
import ast
import copy
import json
import sys
import tempfile
import unittest
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))
import adapter
import examples as ex
import run

K, C = ex.K, ex.C
KEY = ("TEST", "SYNTHETIC", "separate", "exact")


def analytic_cert(case):
    return K.proof.certify(KEY, ex.IDS, case["matrix"], case["c"], case["e"],
                           case["candidate"], case["sha"])


class Geometry(unittest.TestCase):
    def test_signed_turnover_and_all_lots(self):
        for d in (0, 1, 2, 4):
            case = ex.symmetric(d)
            result, proofs, lots = ex.certify_symmetric(d)
            x, c, e = case["x"], case["c"], case["e"]
            T = e + sum(abs(v - old) for v, old in zip(x, c))
            self.assertEqual(T, result["T"])
            self.assertEqual(1 - C.FEE*T, case["capital"])
            self.assertEqual(sum(x), C.V*case["capital"])
            self.assertEqual(result["b"], C.V - 2*d*C.U)
            self.assertEqual(result["wrong_floor"] == result["cap_shares"], d == 0)
            self.assertEqual(result["wrong_A"] == result["A"], d == 0)
            self.assertEqual(result["wrong_residual"] > 0, bool(d))
            for mode in C.MODES:
                p = proofs[mode]
                self.assertEqual((p["dimension"], len(p["rank_pivots"])), (5, 16))
                self.assertGreater(p["inclusion_slack"], 0)
                self.assertGreater(p["gross_min"], 0)
            self.assertEqual([row["target_shares"] for row in lots],
                             [int(v * ex.NAV) for v in x] + [0])
            self.assertEqual([r["rule_status"] for r in lots].count("HOLD"), 2)
            if d == 1:
                self.assertEqual(result["A"], Q(1600045, 1600288))
                self.assertEqual((result["cap_shares"], result["wrong_floor"]), (104841, 104843))

    def test_tangent_and_exact_inverse(self):
        case = ex.symmetric(1)
        x = case["x"]
        matrix, inverse = case["matrix"], case["candidate"]["inverse"]
        G = [case["capital"] + sum(z*v for z, v in zip(x, row)) for row in matrix]
        b = [[(r[i]-r[9])/g for i in range(4, 9)] for r, g in zip(matrix, G)]
        self.assertTrue(all(sum(col) == 0 for col in zip(*b)))
        H = [[sum(s[i]*s[j] for s in b)/60 for j in range(5)] for i in range(5)]
        for i, inv in enumerate(inverse):
            for j, col in enumerate(zip(*H)):
                self.assertEqual(sum(Q(v)*w for v, w in zip(inv, col)), int(i == j))

    def test_kkt_from_unreduced_equations(self):
        case = ex.symmetric(1)
        x, c, A = case["x"], case["c"], case["capital"]
        row = case["matrix"]
        G = [A + sum(r*v for r, v in zip(s, x)) for s in row]
        q = sum(1/g for g in G)/60
        g = [sum(r/z for r, z in zip(col, G))/60 for col in zip(*row)]
        proof = analytic_cert(case)
        h = C.FEE*(q + C.U*sum(g[:4]) + Q(2, 5)*g[9])/(1 + Q(3, 5)*C.FEE)
        lam = g[9] - h
        beta = [g[i]-lam-h*(1 if i < 3 else -1) for i in range(4)]
        self.assertEqual(h, C.FEE*(q+C.U*sum(beta)+C.V*lam))
        self.assertGreater(min(lam, h, *beta), 0)
        self.assertEqual(beta[3] - (g[3]-lam-h), 2*h)
        for i, v in enumerate(x):
            z = (g[i]-lam)/h if i in (10, 11) else 1 if v >= c[i] else -1
            self.assertLessEqual(abs(z), 1)
            upper = beta[i] if i < 4 else 0
            lower = lam + h*z - g[i] if i >= 12 else 0
            self.assertGreaterEqual(lower, 0)
            self.assertEqual(g[i]-lam-upper+lower-z*h, 0)
            self.assertEqual(upper*(C.U*A-v), 0)
            self.assertEqual(lower*v, 0)
            for pair, exact in ((proof["beta"][i], upper), (proof["alpha"][i], lower)):
                self.assertTrue(pair[0] <= exact <= pair[1])

    def test_reject_unsupported_and_wrong_side(self):
        c = [Q(0)]*16
        for fn in (C.face_basis, K.proof.geometry):
            for face in (["hold"]*16, ["sell"] + ["buy"]*15, ["cap+"]*8 + ["buy"]*8):
                with self.assertRaises(C.Reject) as err:
                    fn(KEY, face, c, Q())
                self.assertEqual(err.exception.body["status"], "UNKNOWN")
        bad = ex.symmetric(1)
        bad["candidate"]["face"][3] = "cap+"
        with self.assertRaises(C.Reject):
            C.face_basis(KEY, bad["candidate"]["face"], bad["c"], bad["e"])
        with self.assertRaises(C.Reject):
            analytic_cert(bad)

    def test_corrupted_enclosure_or_rank(self):
        for edit in ("inverse", "center", "sign", "domain", "rank"):
            case = ex.symmetric(1)
            if edit == "inverse":
                case["candidate"]["inverse"][0] = ["0"]*5
            elif edit == "center":
                case["candidate"]["center"][0] = "0.01"
            elif edit == "sign":
                for row in case["matrix"]:
                    row[3] -= 1
            elif edit == "domain":
                case["matrix"][0] = [Q(-5)] * 16
            else:
                for row in case["matrix"]:
                    row[15] = row[14]
            with self.assertRaises(C.Reject) as err:
                analytic_cert(case)
            self.assertEqual(err.exception.body["status"], "UNKNOWN")

    def test_independent_bases_and_dual_audit(self):
        case = ex.symmetric(1)
        with patch.object(C, "face_basis", side_effect=AssertionError):
            proof = analytic_cert(case)
        with patch.object(K.proof, "geometry", side_effect=AssertionError):
            K.verify.audit_face(KEY, proof, case["c"], case["e"])
            C.face_basis(KEY, proof["face"], case["c"], case["e"])
        for field in ("T", "h", "beta"):
            wrong = copy.deepcopy(proof)
            if field == "T":
                wrong["T"] += Q(1, 10**30)
            elif field == "h":
                wrong["h"] = (Q(0), Q(0))
            else:
                wrong["beta"][3] = (Q(0), Q(0))
            with self.assertRaises(C.Reject):
                K.verify.audit_face(KEY, wrong, case["c"], case["e"])

    def test_hold_margin_and_cell_crossing(self):
        _, proofs, _ = ex.certify_symmetric(1)
        first = proofs[C.MODES[0]]
        first["hold_margin"][10] = 0
        data = ex.symmetric(1)
        with self.assertRaisesRegex(C.Reject, "strict kink"):
            K.proof.targets(KEY[:2], ex.IDS, data["positions"], ex.NAV, proofs)
        cells = {mode: dict(face="buy", bounds=[Q(9, 100), Q(1, 10)]) for mode in C.MODES}
        with self.assertRaisesRegex(C.Reject, "no common share cell"):
            K.proof.cell(KEY[:2], 0, Q(1), Q(100), cells)


def stamp(out):
    doc = C.read_json(out / "status.json")
    doc["files"] = {p.name: run.digest(p) for p in out.iterdir() if p.name != "status.json"}
    (out / "status.json").write_bytes(C.encode(doc))


def format_fixture(work, plan, n):
    """Только временный макет формата TEST. Поля журнала вымышлены, исполнения не было"""
    task = K.task.read_task(work, plan["files"]["plan.json"])
    assert task.ids == ex.IDS and task.key[1] == ex.DAY
    folder = work / "out"
    folder.mkdir()
    proofs, candidates = {}, []
    for mode in C.MODES:
        item, proof, x = ex.exact_witness(task, n, mode)
        proofs[mode] = proof
        with localcontext() as ctx:
            ctx.prec = 64
            def serialize(q):
                return str(D(q.numerator) / D(q.denominator))
            tiny = Q(1, 10**22)
            primal = [v - 3*tiny if v else tiny for v in x]
            item.update(primal=[serialize(v) for v in primal],
                        auxiliary=[serialize(abs(v-old)+tiny) for v, old in zip(primal, proof["c"])],
                        levels=[dict(k=i, trials=[], checks=1, decrement2="0") for i in range(3, 23)],
                        residuals=["0"] if n == 2 else [])
        candidates.append(item)
    lots = K.proof.targets(task.key, task.ids, task.positions, task.nav, proofs)
    (folder / "targets.csv").write_bytes(C.table(C.TARGET, lots))
    source = K.task.source_record(task, plan["files"]["plan.json"])
    status = dict(key=task.key, status="PASS", errors=[], proofs=4, searches=4,
                  representations=[dict(key=task.key+mode, status="PASS") for mode in C.MODES])
    for name, value in (("source", source), ("candidate", candidates),
                        ("proof", list(proofs.values())), ("status", status)):
        (folder / (name+".json")).write_bytes(C.encode(value))
    stamp(folder)
    return folder


class Workspace(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.temp = Path(tmp.name)

    def prepare(self, n) -> tuple[Path, dict, dict]:
        work = self.temp / str(n)
        request = ex.request(n)
        saved = copy.deepcopy(request)
        plan = adapter.process(request, work)
        self.assertEqual(saved, request)
        self.assertEqual(plan["status"], "OK")
        self.assertEqual(plan["cwd"], ".")
        self.assertEqual(plan["argv"], ["-I", "-B", "-S", "solve.py", plan["files"]["plan.json"]])
        self.assertEqual(len(plan["files"]), 12)
        for name, sha in plan["files"].items():
            self.assertTrue((work / name).resolve().is_relative_to(work.resolve()))
            self.assertEqual(sha, run.digest(work / name))
        return work, plan, dict(request, op="verify")

    def test_isolated_stage_and_missing_output(self):
        work, plan, req = self.prepare(2)
        self.assertNotIn(str(ROOT), json.dumps(plan))
        reply = adapter.process(req, work)
        self.assertEqual((reply["status"], reply["issues"][0]["reason"]), ("STOP", "NO_EXECUTION"))
        self.assertEqual(adapter.process(dict(req, op="stage"), work)["status"], "STOP")
        with self.assertRaisesRegex(C.Reject, "program hash"):
            adapter.check_program({"kelly/common.py": b"changed"})

    def test_fixture_with_and_without_free_coordinates(self):
        for n in (0, 1, 2):
            work, plan, req = self.prepare(n)
            format_fixture(work, plan, n)
            saved = copy.deepcopy(req)
            result = adapter.process(req, work)
            self.assertEqual(req, saved)
            self.assertEqual(result["status"], "OK", result.get("issues"))
            self.assertEqual(result["searches"], 4)
            self.assertEqual(len(result["targets"]), 17)
            self.assertEqual(result["targets"][ex.EXIT], dict(rule="CELL", shares=0))
            self.assertEqual(sum(r["rule"] == "HOLD" for r in result["targets"].values()), n)
            for name, digest in result["evidence"].items():
                self.assertEqual(run.digest(work / name), digest)

    def test_rehashed_proof_cannot_change_fee(self):
        work, plan, req = self.prepare(2)
        out = format_fixture(work, plan, 2)
        proofs = C.read_json(out / "proof.json")
        proofs[0]["h"][0] = "0"
        (out / "proof.json").write_bytes(C.encode(proofs))
        stamp(out)
        response = adapter.process(req, work)
        self.assertEqual((response["status"], response["issues"][0]["reason"]),
                         ("STOP", "certificate mismatch"))

    def test_candidate_budget_and_representation(self):
        work, plan, req = self.prepare(2)
        out = format_fixture(work, plan, 2)
        original = C.read_json(out / "candidate.json")
        for mutation in ("duplicate", "budget", "residual", "side", "inverse"):
            candidates = copy.deepcopy(original)
            if mutation == "duplicate":
                candidates[1] = candidates[0]
            elif mutation == "budget":
                candidates[0]["levels"][0]["checks"] = 81
            elif mutation == "residual":
                candidates[0]["residuals"] = ["1e-40"]
            elif mutation == "side":
                candidates[0]["face"][0] = "cap+"
            else:
                candidates[0]["inverse"] = [["0"]]
            (out / "candidate.json").write_bytes(C.encode(candidates))
            stamp(out)
            reply = adapter.process(req, work)
            self.assertEqual(reply["status"], "UNKNOWN" if mutation == "inverse" else "STOP")
            self.assertNotIn("targets", reply)
            self.assertTrue(reply["issues"][0]["key"])

    def test_tampered_lot_and_source(self):
        work, plan, req = self.prepare(1)
        out = format_fixture(work, plan, 1)
        path = out / "targets.csv"
        rows = list(C.rows(path))
        rows[-1]["target_shares"] = "1"
        path.write_bytes(C.table(C.TARGET, rows))
        stamp(out)
        self.assertEqual(adapter.process(req, work)["issues"][0]["reason"], "target mismatch")
        (work / "kelly/search.py").write_text("raise AssertionError()\n")
        self.assertEqual(adapter.process(req, work)["issues"][0]["reason"], "stage changed")

    def test_missing_field_or_wrong_account(self):
        req = ex.request(1)
        del req["matrix_sha256"]
        self.assertEqual(adapter.process(req, self.temp / "invalid")["status"], "UNKNOWN")
        work, plan, verify = self.prepare(1)
        format_fixture(work, plan, 1)
        verify["state"]["rights_usd"] = "1"
        self.assertEqual(adapter.process(verify, work)["status"], "STOP")

    def test_static_signal_counts_and_no_fifth_solution(self):
        run.verify_inputs(ROOT)
        archive, signals, stop = run.archive(ROOT)
        self.assertEqual((len(archive), len(signals), sum(s["proofs"] for s in signals)), (36, 9, 32))
        self.assertEqual([r["command"] for r in signals if r["cap_minus"]], [5, 13])
        self.assertEqual([r["command"] for r in signals if r["geometry"] == "eight_caps"], [2, 5])
        self.assertEqual(stop["previous"]["security_id"], "CUSIP.45337C102")
        self.assertEqual(stop["status"], "UNKNOWN")
        self.assertIsNone(stop["certified_target"])
        self.assertEqual(len(stop["issues"]), 4)

    def test_published_limits_and_no_search_import(self):
        old = ROOT / "research/hq_reviews/r59/results/astra"
        # Сравниваем только текст будущей программы с закрепленной версией
        previous = (old / "kelly/search.py").read_text()
        expected = previous.replace("from .common import FEE, U, V",
                                    "from .common import FEE, U, V, Reject, face_basis")
        expected = expected.replace("from .proof import check, geometry", "from .proof import check")
        expected = expected.replace("_, _, buys, A, fixed = geometry(", "buys, A, fixed = face_basis(")
        expected = expected.replace("log = dict(k=k", "log: dict = dict(k=k")
        for reason in ("64 line trials exhausted", "12 refinement checks exhausted"):
            expected = expected.replace(f'check(False, key, "{reason}")',
                                        f'raise Reject(key, "{reason}", "UNKNOWN")')
        self.assertEqual(expected, (HERE / "kelly/search.py").read_text())
        for path in (old / "solve.py", HERE / "solve.py"):
            ast.parse(path.read_text())
        self.assertEqual((old / "solve.py").read_text().splitlines()[1:],
                         (HERE / "solve.py").read_text().splitlines()[1:])
        self.assertFalse(any(s.endswith(".search") and "astra" in s for s in sys.modules))

    def test_output_hashes(self):
        folder = self.temp / "output"
        status = run.run(ROOT, folder)
        self.assertEqual(status["annual"]["status"], "STOP")
        self.assertEqual(status["checks"]["new_searches"], 0)
        self.assertEqual(status["checks"]["numerical_refinements"], 0)
        self.assertEqual(status["checks"]["synthetic_certificates"], 28)
        self.assertEqual(len(list(C.rows(folder / "lots.csv"))), 119)
        witnesses = C.read_json(folder / "synthetic_witnesses.json")
        for d in (0, 1, 2, 4):
            case = ex.symmetric(d)
            for item in witnesses[f"symmetric_{d}"]:
                key = ("H", ex.DAY, item["interp"], item["current"])
                proof = K.proof.certify(key, ex.IDS, case["matrix"], case["c"], case["e"],
                                        item, item["matrix_sha256"])
                self.assertEqual(C.digest(C.encode(proof)), item["proof_sha256"])
        for line in (folder / "sha256.txt").read_text().splitlines():
            sha, name = line.split()
            self.assertEqual(run.digest(folder / name), sha)


if __name__ == "__main__":
    unittest.main(verbosity=2)
