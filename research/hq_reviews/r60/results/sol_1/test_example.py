import csv
from copy import deepcopy
from fractions import Fraction as F
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from research.hq_reviews.r58.results.sol_1 import adapter as portfolio
from research.hq_reviews.r59.results.sol_1 import adapter as stage_adapter
from research.hq_reviews.r59.results.sol_1.solver import certificate
from research.hq_reviews.r59.results.sol_1.solver.account import CASES, Refusal
from research.hq_reviews.r60.results.sol_1.example import (
    BASE_PRICE, CAP, EXIT, HOLD, analytical_targets, full_buy_reserve, packet_at, proof_for, stage_request, threshold_study,
)
from research.hq_reviews.r60.results.sol_1.run import check_staged, main


OUT = HERE / "output"


class ProofTests(unittest.TestCase):
    def test_exact_optimum_and_feasible_hold_in_all_representations(self):
        request = stage_request()
        answer = proof_for(request)
        proof = answer["mathematical_check"]
        self.assertEqual(proof["covariance_diagonal"], F(1, 1920))
        self.assertEqual(proof["objective_hessian"], F(-1, 640))
        self.assertEqual(proof["capital"], F(1599985, 1600048))
        self.assertEqual(proof["continuous_cap_shares"], F(6399940, 100003))
        self.assertEqual(proof["hold_gradient"], F(1, 40960))
        self.assertGreater(proof["hold_slack"], 0)
        self.assertGreater(proof["cap_multiplier"], 0)
        self.assertGreater(proof["min_gross"], F(98, 100))
        self.assertEqual(proof["hold_without_fee"], {"weight": F(5, 64), "shares": 50})
        self.assertEqual(tuple(proof["representations"]), CASES)
        hashes = set()
        for case in proof["representations"].values():
            hashes.add(case["matrix_sha256"])
            self.assertEqual(case["positive_pivots"], 16)
            self.assertEqual(case["cap_weight"], proof["weights"][CAP])
            self.assertEqual(case["hold_weight"], F(1, 16))
        self.assertEqual(len(hashes), 1)
        self.assertEqual(answer["targets"][CAP], {"shares": 63, "rule": "CELL"})
        self.assertEqual(answer["targets"][HOLD], {"shares": 40, "rule": "HOLD"})
        self.assertEqual(answer["targets"][EXIT], {"shares": 0, "rule": "CELL"})

    def test_stage_matches_the_problem_and_verify_refuses_absent_evidence(self):
        req = stage_request()
        original = deepcopy(req)
        with TemporaryDirectory() as temp:
            path = Path(temp) / "stage"
            with patch.object(certificate, "linear_solution", side_effect=AssertionError("решение системы")):
                stage = stage_adapter.process(req, path)
                self.assertEqual(stage["status"], "OK")
                self.assertEqual(len(check_staged(path, req, proof_for(req), stage)), 64)
                result = stage_adapter.process({**req, "op": "verify"}, path)
            self.assertEqual(result["status"], "UNKNOWN")
            self.assertEqual(result["issues"][0]["key"], "M/2019-12-31/evidence/certificates.json")
            self.assertFalse((path / "evidence").exists())
        self.assertEqual(req, original)
        self.assertFalse(any(name.endswith(".solver.search") for name in sys.modules))

    def test_tampering_with_rank_changes_the_analytical_problem(self):
        request = stage_request()
        request["forecast"]["ranks"][0][0] = 0.5
        with self.assertRaises(Refusal):
            proof_for(request)


class ReserveTests(unittest.TestCase):
    def test_micro_cash_threshold_preserves_target_and_required_sale(self):
        limit = full_buy_reserve()
        self.assertEqual(limit, 1_654_246_125)
        targets = analytical_targets(BASE_PRICE)
        for cash, sent, reserved in ((limit - 1, 62, 1_627_988_250), (limit, 63, limit)):
            with self.subTest(cash=cash):
                request, response = packet_at(BASE_PRICE, cash, targets)
                by_sid = {row["security_id"]: row for row in response["orders"]}
                self.assertEqual(request["targets"][CAP]["shares"], 63)
                self.assertEqual(by_sid[CAP]["change"], sent)
                self.assertEqual((by_sid[EXIT]["change"], by_sid[EXIT]["required_exit"]), (-10, True))
                self.assertEqual(response["reserve_micro"], reserved)

    def test_two_price_boundaries_exactly_match_rebuilt_problems(self):
        rows, condition = threshold_study()
        self.assertEqual(condition["last_mark_cents_for_full_target_at_threshold"], 2500)
        self.assertEqual(condition["last_mark_cents_for_next_integer"], 2499)
        expected = [(2500, 63, 62), (2500, 63, 63), (2501, 63, 62), (2499, 64, 63)]
        for row, (mark, target, sent) in zip(rows, expected, strict=True):
            with self.subTest(case=row["case"]):
                solved_by_formula = proof_for(stage_request(mark, row["cash_micro"]))
                self.assertEqual((row["price_cents"], solved_by_formula["targets"][CAP]["shares"], row["cap_sent"]),
                                 (mark, target, sent))

    def test_zero_cash_cannot_use_unsettled_or_proceeds_for_buy(self):
        request, response = packet_at(BASE_PRICE, 0, analytical_targets(BASE_PRICE))
        self.assertGreater(request["account"]["unsettled"][0]["amount_micro"], full_buy_reserve())
        self.assertEqual(response["orders"],
                         [dict(security_id=EXIT, held=10, change=-10, limit_cents=4750, required_exit=True)])
        self.assertEqual(response["reserve_micro"], 0)


class ReleaseTests(unittest.TestCase):
    def test_published_input_answer_and_stops(self):
        request = json.loads((OUT / "M.json").read_bytes())
        expected = json.loads((OUT / "M_expected.json").read_bytes())
        packet_request = json.loads((OUT / "packet_request.json").read_bytes())
        packet_response = json.loads((OUT / "packet_expected.json").read_bytes())
        self.assertNotIn("targets", request)
        self.assertEqual(packet_request["targets"], expected["targets"])
        self.assertEqual(portfolio.process(packet_request), packet_response)
        report = json.loads((OUT / "receipt.json").read_bytes())
        self.assertEqual((report["search_calls"], report["annual_authorization"], report["submission"], report["verified"]),
                         (0, "NOT_GRANTED", "STOP", "UNKNOWN"))
        with (OUT / "thresholds.csv").open(newline="") as stream:
            self.assertEqual(len(list(csv.DictReader(stream))), 4)

    def test_full_workflow_has_no_subprocess_or_search_and_repeats_bytes(self):
        with TemporaryDirectory() as temp:
            output = Path(temp) / "out"
            with (
                patch.object(subprocess, "Popen", side_effect=AssertionError("запуск процесса")),
                patch.object(certificate, "linear_solution", side_effect=AssertionError("решение системы")),
            ):
                self.assertEqual(main([str(ROOT), str(output)]), 0)
            expected = sorted(f.relative_to(OUT) for f in OUT.rglob("*") if f.is_file())
            actual = sorted(f.relative_to(output) for f in output.rglob("*") if f.is_file())
            self.assertEqual(actual, expected)
            for name in expected:
                self.assertEqual((output / name).read_bytes(), (OUT / name).read_bytes(), name)


if __name__ == "__main__":
    unittest.main()
