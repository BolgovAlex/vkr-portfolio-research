import csv
from copy import deepcopy
from datetime import date, timedelta
from fractions import Fraction
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from typing import Any
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from research.hq_reviews.r59.results.sol_1.adapter import process, stage_input
from research.hq_reviews.r59.results.sol_1.solver.account import CASES, TARGETS, certified_target, matrix_hash
from research.hq_reviews.r59.results.sol_1.solver import certificate
from research.hq_reviews.r59.results.sol_1.solver.proof import exact_face, target_rows
from research.hq_reviews.r59.results.sol_1.solver.scenarios import build
from research.hq_reviews.r59.results.sol_1.solver.wire import PLAN, csv_bytes, hash_bytes, json_bytes


SIGNAL = "2020-06-30"
ACTIVE = tuple(f"S{i:02}" for i in range(16))
EXIT = "ZZ_OLD"
OUT = HERE / "output"


def artificial_request() -> dict[str, Any]:
    # Искусственный выпуск S00 с высокой средней доходностью для грани с потолком
    starts = [date(2019, 1, 1) + timedelta(days=4 * n) for n in range(60)]
    intervals = [[(start + timedelta(days=d)).isoformat() for d in range(3)] for start in starts]
    ranks = [[0.4 if row == column + 1 else 0.3 for column in range(16)] for row in range(60)]
    history = [[0.09, 0.10, 0.11]] + [[-0.08, -0.05, -0.02] for _ in ACTIVE[1:]]
    forecast = dict(signal=SIGNAL, ids=list(ACTIVE), intervals=intervals, ranks=ranks, weight="1/60",
                    training_dates=[value.isoformat() for value in starts], last_train_exit=intervals[-1][-1],
                    forecasts=dict(history=history))
    _, matrices = build(forecast, SIGNAL, ACTIVE)
    held = {"S01": 3, EXIT: 4}
    prices = {**dict.fromkeys(ACTIVE, "100"), "S01": "80", EXIT: "50"}
    holdings = [dict(model="M", signal=SIGNAL, security_id=sid, held_shares=str(held.get(sid, 0)),
                     mark_usd=price) for sid, price in prices.items()]
    quotes = [dict(signal=SIGNAL, security_id=sid, active="1" if sid in ACTIVE else "0",
                   signal_at_utc=SIGNAL + "T23:00:00+00:00", mark_usd=price) for sid, price in prices.items()]
    state = dict(model="M", signal=SIGNAL, nav_usd="10000", settled_usd="9560", unsettled_usd="0", rights_usd="0")
    return dict(op="stage", model="M", date=SIGNAL, state=state, holdings=holdings, quotes=quotes, forecast=forecast,
                matrix_sha256={mode: matrix_hash(matrix) for mode, matrix in matrices.items()})


def write_artificial_evidence(request, work):
    """Записать искусственные документы для одной заранее заданной грани"""
    account, cases, _, plan = stage_input(request)
    labels = dict.fromkeys(ACTIVE, "zero") | {"S00": "top_buy"}
    proofs, candidates, records = {}, {}, {}
    for name in CASES:
        case = cases[name]
        proof = exact_face(case, labels, False)
        if proof["status"] != "CERTIFIED":
            raise AssertionError(proof)
        proofs[name] = proof
        candidates[name] = dict(status="HYPOTHESIS", search_calls=1, risky_active=False, labels=labels,
                                iterations=1, max_violation_hex=float(0).hex(),
                                weights_hex={sid: float(proof["positions"][sid]["weight"]).hex() for sid in ACTIVE},
                                turnover_epigraph_hex={sid: float(abs(proof["positions"][sid]["weight"]
                                                                      - case.current[sid])).hex() for sid in ACTIVE})
        records[name] = dict(matrix_sha256=case.matrix_sha256, labels=labels, risky_active=False, proof=proof)
    rows, issues = target_rows(account, proofs)
    if issues:
        raise AssertionError(issues)
    evidence = work / "evidence"
    evidence.mkdir()
    targets, candidate_bytes = csv_bytes(TARGETS, rows), json_bytes(candidates)
    (evidence / "targets.csv").write_bytes(targets)
    (evidence / "candidates.json").write_bytes(candidate_bytes)
    report = dict(status="PASS", model="M", signal=SIGNAL, searches=4, issues=[], cases=records,
                  request_sha256=plan["request_sha256"], candidates_sha256=hash_bytes(candidate_bytes),
                  targets_sha256=hash_bytes(targets))
    (evidence / "certificates.json").write_bytes(json_bytes(report))
    return rows


class PrepareTests(unittest.TestCase):
    def test_isolated_load_and_stage_bytes(self):
        spec = spec_from_file_location("direct_m_test", HERE / "adapter.py")
        self.assertIsNotNone(spec)
        assert spec is not None and spec.loader is not None
        direct = module_from_spec(spec)
        spec.loader.exec_module(direct)
        with TemporaryDirectory() as temporary:
            p = Path(temporary)
            req = artificial_request()
            original = deepcopy(req)
            first = direct.process(req, p / "first")
            shuffled = dict(reversed(list(req.items())))
            shuffled["holdings"], shuffled["quotes"] = req["holdings"][::-1], req["quotes"][::-1]
            second = process(shuffled, p / "second")
            self.assertEqual(req, original)
            self.assertEqual(first, second)
            self.assertEqual(first["status"], "OK")
            self.assertEqual((first["cwd"], first["argv"]), (".", ["-I", "-B", "solve.py"]))
            self.assertEqual((p / "first" / PLAN).read_bytes(), (p / "second" / PLAN).read_bytes())
            for name, digest in first["files"].items():
                raw = (p / "first" / name).read_bytes()
                self.assertEqual(digest, hash_bytes(raw))
                if name.endswith(".py"):
                    compile(raw, name, "exec")
            self.assertFalse(any(name == "solver.search" or name.endswith(".solver.search") for name in sys.modules))
            self.assertEqual(direct.process(req, p / "first")["status"], "STOP")

    def test_stage_rejects_bad_state_forecast_and_exit(self):
        valid = artificial_request()
        with TemporaryDirectory() as temporary:
            folder = Path(temporary) / "job"
            for failure in ("wrong_hash", "future_training", "out_of_order_ids", "missing_exit", "wrong_quote"):
                with self.subTest(failure=failure):
                    req = deepcopy(valid)
                    if failure == "wrong_hash":
                        req["matrix_sha256"]["once"] = "0" * 64
                    if failure == "future_training":
                        req["forecast"]["last_train_exit"] = SIGNAL
                    if failure == "out_of_order_ids":
                        req["forecast"]["ids"][:2] = ["S01", "S00"]
                    if failure == "missing_exit":
                        req["holdings"] = req["holdings"][:-1]
                        req["quotes"] = req["quotes"][:-1]
                    if failure == "wrong_quote":
                        req["quotes"][-1]["mark_usd"] = "55"
                    self.assertEqual(process(req, folder)["status"], "STOP")
                    self.assertFalse(folder.exists())

    def test_singular_population_stops_before_search(self):
        req = artificial_request()
        req["forecast"]["ranks"] = [[0.3] * 16 for _ in range(60)]
        _, matrices = build(req["forecast"], SIGNAL, ACTIVE)
        req["matrix_sha256"] = {name: matrix_hash(matrix) for name, matrix in matrices.items()}
        with TemporaryDirectory() as p:
            answer = process(req, Path(p) / "singular")
        self.assertEqual(answer["status"], "UNKNOWN")
        self.assertTrue(answer["issues"][0]["key"].endswith("separate/exact"))


class VerifyTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.work = Path(scratch.name) / "job"
        request = artificial_request()
        self.assertEqual(process(request, self.work)["status"], "OK")
        self.req = {**request, "op": "verify"}
        self.evidence = self.work / "evidence"

    def save_report(self, change):
        path = self.evidence / "certificates.json"
        report = json.loads(path.read_bytes())
        change(report)
        path.write_bytes(json_bytes(report))

    def save_targets(self, rows):
        data = csv_bytes(TARGETS, rows)
        (self.evidence / "targets.csv").write_bytes(data)
        self.save_report(lambda doc: doc.update(targets_sha256=hash_bytes(data)))

    def test_required_evidence_and_success_for_known_top_face(self):
        absent = process(self.req, self.work)
        self.assertEqual(absent["status"], "UNKNOWN")
        self.assertTrue(absent["issues"][0]["key"].endswith("certificates.json"))
        write_artificial_evidence(self.req, self.work)
        with patch.object(certificate, "linear_solution", side_effect=AssertionError("решение системы в verify")):
            result = process(self.req, self.work)
        self.assertEqual((result["status"], result["searches"]), ("OK", 4))
        self.assertEqual(result["targets"]["S00"], {"shares": 9, "rule": "CELL"})
        self.assertEqual(result["targets"][EXIT], {"shares": 0, "rule": "CELL"})
        for path, digest in result["evidence"].items():
            self.assertEqual(hash_bytes((self.work / path).read_bytes()), digest)

    def test_tampered_active_ceiling_is_rejected_by_exact_equations(self):
        write_artificial_evidence(self.req, self.work)
        case = "separate/exact"
        path = self.evidence / "candidates.json"
        records = json.loads(path.read_bytes())
        records[case]["labels"]["S00"] = "buy"
        candidate_bytes = json_bytes(records)
        path.write_bytes(candidate_bytes)

        def mutate(doc):
            doc["cases"][case]["labels"]["S00"] = "buy"
            doc["candidates_sha256"] = hash_bytes(candidate_bytes)
        self.save_report(mutate)
        answer = process(self.req, self.work)
        self.assertEqual(answer["status"], "STOP")
        self.assertIn("separate/exact", answer["issues"][0]["key"])
        self.assertIn("грань", answer["issues"][0]["reason"])

    def test_missing_one_of_four_is_unknown(self):
        write_artificial_evidence(self.req, self.work)
        self.save_report(lambda doc: doc["cases"].pop("once/binary64"))
        answer = process(self.req, self.work)
        self.assertEqual(answer["status"], "UNKNOWN")
        self.assertTrue(answer["issues"][0]["key"].endswith("once/binary64"))

    def test_swapped_issue_and_absent_exit_never_release_packet(self):
        rows = write_artificial_evidence(self.req, self.work)
        swapped = [(*row[:2], "S01" if row[2] == "S00" else "S00" if row[2] == "S01" else row[2], *row[3:])
                   for row in rows]
        self.save_targets(swapped)
        result = process(self.req, self.work)
        self.assertEqual(result["status"], "STOP")
        self.assertNotIn("targets", result)
        self.save_targets([row for row in rows if row[2] != EXIT])
        result = process(self.req, self.work)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertTrue(result["issues"][0]["key"].endswith(EXIT))

    def test_same_matrix_different_current_account_and_forged_current_in_proof(self):
        write_artificial_evidence(self.req, self.work)
        altered = deepcopy(self.req)
        altered["holdings"][1]["held_shares"] = "2"
        altered["state"]["settled_usd"] = "9640"
        self.assertEqual(process(altered, self.work)["status"], "STOP")
        self.save_report(lambda doc: doc["cases"]["once/exact"]["proof"]["positions"]["S01"].update(current="0"))
        answer = process(self.req, self.work)
        self.assertEqual(answer["status"], "STOP")
        self.assertTrue(answer["issues"][0]["key"].endswith("S01/current"))

    def test_hold_and_boundary_of_exact_lot_cell(self):
        account, _, _, _ = stage_input(self.req)
        current = Fraction(3 * 80, 10000)
        hold = {name: dict(weight=current, classification="hold_interior", hold_slack=Fraction(1, 10_000))
                for name in CASES}
        hold["once/binary64"]["weight"] = current - Fraction(1, 10**17)
        self.assertEqual(certified_target(hold, account, "S01")[:2], ("HOLD", 3))
        hold["once/binary64"]["hold_slack"] = Fraction(0)
        self.assertEqual(certified_target(hold, account, "S01")[:2], ("UNKNOWN", None))


class ReleaseTests(unittest.TestCase):
    def test_static_outputs(self):
        evidence = json.loads((OUT / "covariance_witnesses.json").read_bytes())
        self.assertEqual(len(evidence), 24)
        for row in evidence.values():
            pivots = [Fraction(x) for x in row["pivots"]]
            self.assertEqual(len(pivots), 16)
            self.assertGreater(min(pivots), 0)
        control = json.loads((OUT / "third_packet_control.json").read_bytes())
        self.assertEqual(len(control["targets"]), 20)
        self.assertEqual(control["required_exits"], 4)
        self.assertEqual(control["submission"], "STOP")
        with (OUT / "jobs.csv").open(newline="") as stream:
            jobs = list(csv.DictReader(stream))
        self.assertEqual(len(jobs), 3)
        self.assertEqual(jobs[-1]["exit_value_micro"], "11748790000")
        self.assertEqual(jobs[-1]["exit_fee_micro"], "3524637")
        self.assertTrue(all(row["verify"] == "UNKNOWN" for row in jobs))
        receipt = json.loads((OUT / "receipt.json").read_bytes())
        self.assertEqual((receipt["signals"], receipt["transitions"], receipt["annual_slots"], receipt["searches_run"]),
                         (12, 252, 72, 0))

    def test_byte_repeat_without_search(self):
        with TemporaryDirectory() as temp:
            output = Path(temp) / "out"
            subprocess.run([sys.executable, "-I", "-B", str(HERE / "run.py"), str(ROOT), str(output)], check=True)
            expected = sorted(f.relative_to(OUT) for f in OUT.rglob("*") if f.is_file())
            actual = sorted(f.relative_to(output) for f in output.rglob("*") if f.is_file())
            self.assertEqual(actual, expected)
            for name in expected:
                self.assertEqual((output / name).read_bytes(), (OUT / name).read_bytes(), name)


if __name__ == "__main__":
    unittest.main()
