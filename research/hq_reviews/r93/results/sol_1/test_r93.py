from copy import deepcopy
from fractions import Fraction
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

import decision
from experiments import CENT_MICRO, case_requests, check_packet, evaluate, probe, refusal_examples
from r93_sol1_inputs import MANIFEST, ROOT, ROUND
from report import summary, tables
from run import run


class Sol1Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        requests, cls.hashes, cls.failures = case_requests(ROOT)
        cls.cases = [evaluate(request) for request in requests]
        cls.first = cls.cases[0]
        cls.second = cls.cases[1]
        cls.other_start = cls.cases[2]
        cls.sid = "CUSIP.ZZ0000016"

    def test_isolated_starts_have_a_single_positive_lot_in_all_cases(self):
        self.assertEqual(self.failures, [])
        self.assertEqual(len(self.cases), 4)
        for case in [self.first, self.other_start]:
            with self.subTest(signal=case.request["signal"]):
                self.assertEqual(case.response["status"], "OK")
                self.assertEqual(case.verification, {"status": "OK"})
                self.assertEqual(case.answer["request_sha256"], decision.kit.digest(case.request))
                self.assertEqual(set(case.answer["proof"]), set(decision.CASES))
                self.assertEqual(set(case.answer["targets"]), set(case.request["active"]))
                positive = {sid: value for sid, value in case.answer["targets"].items() if value["shares"]}
                self.assertEqual(positive, {self.sid: {"shares": 589, "rule": "CELL"}})
                for proof in case.answer["proof"].values():
                    self.assertEqual(proof["selected"], self.sid)
                    self.assertEqual(proof["phase"], decision.FIRST)
                    selected = proof["positions"][self.sid]
                    self.assertTrue(589 <= Fraction(selected["lot"]) < 590)
                    self.assertEqual(Fraction(selected["residual"]), 0)
                    self.assertEqual(Fraction(proof["capital"]), 1 - decision.FEE * Fraction(selected["weight"]))

    def test_centered_moments_and_gradients_in_all_coordinates(self):
        req = self.first.request
        names, matrices = decision.previous.scenarios.build(req["forecast"], req["signal"], req["active"])
        for variant in decision.CASES:
            with self.subTest(variant=variant):
                mat = matrices[variant.split("/")[0]]
                proof = self.first.answer["proof"][variant]
                columns = [list(map(Fraction, column)) for column in zip(*mat, strict=True)]
                means = [sum(column) / 60 for column in columns]
                self.assertEqual(proof["mean"], list(map(str, means)))
                centered = [[r - mu for r in column] for column, mu in zip(columns, means, strict=True)]
                cov = [[sum(a * b for a, b in zip(left, right, strict=True)) / 60 for right in centered]
                       for left in centered]
                self.assertEqual(proof["covariance"], [list(map(str, row)) for row in cov])
                x = Fraction(proof["positions"][self.sid]["weight"])
                self.assertGreater(cov[0][0], 0)
                self.assertTrue(all(Fraction(pivot) > 0 for pivot in proof["covariance_pivots"]))
                for i, sid in enumerate(names):
                    derived = means[i] - decision.FEE - 3 * cov[i][15] * x
                    p = proof["positions"][sid]
                    self.assertEqual(str(derived), p["residual"])
                    if sid != self.sid:
                        self.assertLess(derived, 0)

    def test_scenario_floor_and_exposure(self):
        sig = decision.check_request(self.first.request)
        laws = decision.first_laws(sig, self.first.request)
        for case, proof in self.first.answer["proof"].items():
            x = Fraction(proof["positions"][self.sid]["weight"])
            capital = Fraction(proof["capital"])
            gross = [capital + row[15] * x for row in laws[case.split("/")[0]].rows]
            self.assertEqual(len(gross), 60)
            self.assertEqual(min(gross), Fraction(proof["gross_min"]))
            self.assertGreater(min(gross), decision.MIN_GROSS)
            self.assertGreater(decision.CAP * capital, x)
            self.assertGreater(decision.RISKY * capital, x)

    def test_first_packet_reserve_at_signal_and_limit(self):
        for case in [self.first, self.other_start]:
            self.assertEqual(len(case.packet["orders"]), 1)
            order = case.packet["orders"][0]
            self.assertEqual((order["security_id"], order["change"], order["limit_cents"]), (self.sid, 589, 1138))
            self.assertEqual(case.cash["buy_signal_micro"], 6_384_760_000)
            self.assertEqual(case.cash["buy_limit_premium_micro"], 318_060_000)
            self.assertEqual(case.cash["buy_fee_micro"], 2_010_846)
            self.assertEqual(case.cash["buy_reserve_micro"], 6_704_830_846)
        invalid = self.first.packet | {"reserve_micro": self.first.packet["reserve_micro"] - 1}
        with self.assertRaises(decision.r58.Refusal) as failure:
            check_packet(self.first.request, self.first.answer["targets"], invalid)
        self.assertEqual(failure.exception.status, "STOP")

    def test_second_probes_use_own_quantities_and_original_face(self):
        for case in [self.second, self.cases[3]]:
            self.assertEqual(case.response["status"], "OK")
            positive = {sid for sid, target in case.answer["targets"].items() if target["shares"]}
            self.assertEqual(positive, {"CUSIP.ZZ0000002", "CUSIP.ZZ0000003", "CUSIP.ZZ0000004", "CUSIP.ZZ0000017"})
            for proof in case.answer["proof"].values():
                self.assertNotIn("phase", proof)
                cap = decision.CAP * Fraction(proof["capital"])
                self.assertTrue(all(Fraction(proof["positions"][sid]["weight"]) == cap for sid in positive))
            exit_order = next(row for row in case.packet["orders"] if row["required_exit"])
            self.assertEqual((exit_order["security_id"], exit_order["change"]), ("CUSIP.ZZ0000001", -47))
        self.assertEqual(self.second.cash["buy_reserve_micro"], 40_162_085_012)
        self.assertEqual(self.cases[3].cash["buy_reserve_micro"], 40_158_113_821)

    def test_later_empty_account_cannot_select_initial_problem(self):
        req = deepcopy(self.second.request)
        req["account"] = probe.isolated_account("M", req["signal"], [], req["marks_cents"])
        response = decision.process(req)
        self.assertEqual(response["status"], "OK")
        self.assertNotIn("phase", response["proof"]["separate/exact"])
        self.assertEqual(sum(row["shares"] > 0 for row in response["targets"].values()), 4)
        self.assertEqual(decision.verify(req, response), {"status": "OK"})

    def test_tampering_and_required_price_statuses(self):
        checks = refusal_examples(self.first, self.second)
        self.assertEqual({name: row["status"] for name, row in checks.items()},
                         dict(covariance="STOP", floor="STOP", missing_proof="UNKNOWN",
                              active_order="STOP", missing_mark="UNKNOWN", reuse_next_day="STOP"))
        for row in checks.values():
            self.assertTrue(row["issues"])

    def test_cannot_move_evidence_between_even_matching_initial_targets(self):
        self.assertEqual(decision.verify(self.other_start.request, self.first.answer)["status"], "STOP")
        transplant = deepcopy(self.first.answer)
        transplant["request_sha256"] = decision.kit.digest(self.second.request)
        self.assertEqual(decision.verify(self.second.request, transplant)["status"], "STOP")

    def test_tampered_capital_floor_and_stale_price(self):
        for field in ("capital", "risky_slack", "gross_min"):
            proof = deepcopy(self.first.answer)
            proof["proof"]["once/exact"][field] = "2"
            self.assertEqual(decision.verify(self.first.request, proof)["status"], "STOP")
        request = deepcopy(self.first.request)
        request["marks_cents"][self.sid] += 1
        self.assertEqual(decision.process(request)["status"], "STOP")
        request = deepcopy(self.first.request)
        request["matrix_sha256"]["once"] = "0" * 64
        self.assertEqual(decision.process(request)["status"], "STOP")

    def test_first_requires_owned_empty_account_and_exact_capital(self):
        request = deepcopy(self.first.request)
        request["account"]["stock"][self.sid] = 1
        request["account"]["marks_cents"][self.sid] = request["marks_cents"][self.sid]
        request["account"]["cash_micro"] -= request["marks_cents"][self.sid] * CENT_MICRO
        self.assertEqual(decision.process(request)["status"], "STOP")
        request = deepcopy(self.first.request)
        request["account"]["model"] = "H"
        self.assertEqual(decision.process(request)["status"], "STOP")

    def test_gamma_intersection_keeps_precise_open_and_closed_ends(self):
        for case in [self.first, self.other_start]:
            bounds = case.interval
            lower, upper = Fraction(bounds["lower_open"]), Fraction(bounds["upper_closed"])
            self.assertLess(lower, 3)
            self.assertLess(3, upper)
            self.assertEqual(bounds["lower_cases"], ["separate/exact", "separate/binary64"])
            self.assertEqual(bounds["upper_cases"], ["once/exact", "once/binary64"])
            for variant, row in bounds["by_case"].items():
                scale = Fraction(row["lot_scale"])
                mode_lower, mode_upper = Fraction(row["lower_open"]), Fraction(row["upper_closed"])
                self.assertEqual(scale / mode_lower, 590)
                self.assertEqual(scale / mode_upper, 589)
                self.assertLessEqual(mode_lower, lower)
                self.assertGreaterEqual(mode_upper, upper)
                self.assertEqual(int(scale / upper), 589)
                if variant in bounds["lower_cases"]:
                    self.assertEqual(int(scale / lower), 590)
                if variant in bounds["upper_cases"]:
                    just_above = upper + Fraction(1, 10**12)
                    self.assertEqual(int(scale / just_above), 588)

    def test_gamma_contact_and_other_coordinates_are_global(self):
        for row in self.first.interval["by_case"].values():
            contact = Fraction(row["gamma_at_cap"])
            mu, variance = Fraction(row["mean"]), Fraction(row["variance"])
            self.assertEqual((mu - decision.FEE) / (variance * contact), Fraction(row["axis_cap"]))
            self.assertLess(contact, Fraction(row["lower_open"]))
            self.assertGreater(Fraction(row["gross_min_at_cap"]), decision.MIN_GROSS)
            self.assertGreater(Fraction(row["risky_slack_at_cap"]), 0)
            self.assertEqual(len(row["residuals"]), 15)
            self.assertTrue(all(Fraction(value) < 0 for value in row["residuals"].values()))

    def test_all_output_table_rows_are_supported(self):
        sizes = {}
        for name, columns, rows in tables(self.cases):
            rows = list(rows)
            self.assertTrue(all(len(row) == len(columns) for row in rows))
            sizes[name] = len(rows)
        self.assertEqual(sizes, {"packets": 4, "lots": 264, "gamma": 8})
        result, _ = summary(self.cases, self.hashes, [])
        self.assertEqual(result["status"], "OK")
        self.assertEqual((result["market"], result["execution"], result["annual_result"]), ("STOP", "UNKNOWN", "UNKNOWN"))

    def test_partial_inputs_keep_verified_other_start(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            for rel in (MANIFEST, ROUND / "shared/control_2019.json"):
                new = root / rel
                new.parent.mkdir(parents=True, exist_ok=True)
                new.write_bytes((ROOT / rel).read_bytes())
            output = root / "output"
            self.assertEqual(run(root, output), 1)
            status = json.loads((output / "summary.json").read_bytes())
            self.assertEqual((status["status"], status["verified_packets"]), ("STOP", 2))
            self.assertEqual(list(status["gamma_by_start"]), ["2019"])
            self.assertEqual(status["refusals"][0]["year"], "2021")

    def test_search_and_legacy_drivers_never_loaded(self):
        self.assertTrue({"solver.search", "solver.stage", "solve", "march"}.isdisjoint(sys.modules))
        self.assertFalse(any(name.startswith("_r93_sol1_search_") or name.startswith("_r92_sol1_stage_")
                             for name in sys.modules))


if __name__ == "__main__":
    unittest.main()
