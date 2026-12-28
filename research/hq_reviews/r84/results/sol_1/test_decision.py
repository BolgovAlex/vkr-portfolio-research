"""Авторские проверки четырех доказательств, целых целей и кассы R84"""

from copy import deepcopy
from fractions import Fraction as F
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parent))

from decision import CAP, CASES, FEE, GAMMA, MIN_GROSS, ROOT, ROUND, START_NAV, YEARS, build_context, kit, process, verify
from experiments import cash_experiment, covered_states, different_targets_same_packet, fixture_request, with_receivable
from run import read_json, representation_rows, signal_rows


class ResearchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = {year: read_json(ROOT / ROUND / "shared" / f"control_{year}.json") for year in YEARS}
        cls.first = {year: min(case["signals"]) for year, case in cls.cases.items()}
        cls.mixed = {year: sorted(case["signals"])[1] for year, case in cls.cases.items()}
        cls.mixed_request = fixture_request(cls.cases["2021"], cls.mixed["2021"])
        cls.mixed_answer = process(cls.mixed_request)

    def rejected(self, result, status, key):
        self.assertEqual(set(result), {"status", "issues"})
        self.assertEqual(result["status"], status, result)
        self.assertIn(key, result["issues"][0]["key"])
        self.assertTrue(result["issues"][0]["reason"])

    def test_all_24_states_and_96_proofs(self):
        decisions = covered_states(list(self.cases.values()))
        self.assertEqual(len(decisions), 24)
        self.assertEqual(len(representation_rows(decisions)), 96)
        self.assertEqual(len(signal_rows(decisions)), 24)
        for row in decisions:
            signal = row["signal"]
            case = self.cases[row["year"]]
            request = kit.decision(row["year"], "M", signal, case["signals"][signal], case["template"], row["account"])
            self.assertEqual(tuple(row["proof"]), CASES)
            self.assertEqual(row["request_sha256"], kit.digest(request))
            self.assertEqual(set(row["targets"]), set(row["active"]) | row["account"]["stock"].keys())
            selected = {row["active"][i] for i in (0, 1, 2, 15)}
            self.assertEqual({sid for sid, target in row["targets"].items() if target["shares"]}, selected)
            self.assertEqual({row["targets"][sid]["shares"] for sid in selected}, {999})
            for proof in row["proof"].values():
                self.assertEqual(len(proof["covariance_pivots"]), 16)
                self.assertTrue(all(F(value) > 0 for value in proof["covariance_pivots"]))
                self.assertGreaterEqual(F(proof["gross_min"]), MIN_GROSS)
                self.assertGreater(F(proof["risky_slack"]), 0)
                self.assertEqual(F(proof["capital"]), 1 - FEE * F(proof["turnover"]))
                if signal != self.first[row["year"]]:
                    signs = [F(proof["positions"][sid]["subgradient"]) for sid in selected]
                    self.assertEqual(sorted(signs), [-1, 1, 1, 1])
                    self.assertEqual(len(row["account"]["stock"].keys() - set(row["active"])), 1)
                    self.assertGreater(F(proof["exit_turnover"]), 0)

    def test_initial_accounts_for_two_years(self):
        self.assertEqual(GAMMA, 3)
        for year in YEARS:
            request = fixture_request(self.cases[year], self.first[year])
            answer = process(request)
            self.assertEqual(verify(request, answer), {"status": "OK"})
            self.assertEqual(F(answer["proof"]["separate/exact"]["capital"]), F(25000, 25003))
            sid = request["active"][0]
            modified = deepcopy(request)
            modified["account"].update(stock={sid: 1}, marks_cents={sid: 1000}, cash_micro=START_NAV - 10_000_000)
            self.rejected(process(modified), "STOP", "account")

    def test_verified_answer_survives_json_roundtrip_and_keeps_request(self):
        request = deepcopy(self.mixed_request)
        before = deepcopy(request)
        answer = json.loads(json.dumps(process(request), allow_nan=False))
        self.assertEqual(request, before)
        with patch("decision.issue_proof", side_effect=AssertionError("проверка генерирует решение заново")):
            self.assertEqual(verify(request, answer), {"status": "OK"})
        self.assertEqual(request, before)

    def test_physical_cut_of_future_rows_preserves_current_decision(self):
        case = self.cases["2021"]
        signal = self.mixed["2021"]
        available = dict(case, signals={s: row for s, row in case["signals"].items() if s <= signal},
                         sessions={d: row for d, row in case["sessions"].items() if d <= signal})
        with TemporaryDirectory() as directory:
            path = Path(directory) / "prefix.json"
            path.write_text(json.dumps(available), encoding="utf-8")
            request = fixture_request(read_json(path), signal)
        self.assertEqual(request, self.mixed_request)
        self.assertEqual(process(request), self.mixed_answer)

    def test_changed_proof_values_are_checked_with_same_targets_and_digest(self):
        sid = self.mixed_request["active"][0]
        mutations = (
            (("capital",), "1", "/capital"),
            (("gross_min",), "1", "/gross_min"),
            (("fee_width",), "1/10", "/fee_width"),
            (("covariance_pivots", 0), "0", "/covariance"),
            (("positions", sid, "cap_multiplier"), "0", "/fee_width"),
            (("positions", sid, "subgradient"), "1", sid),
            (("positions", sid, "lot"), "999", sid),
            (("positions", sid, "floor"), 998, sid),
        )
        for path, replacement, expected in mutations:
            with self.subTest(path=path):
                bad = deepcopy(self.mixed_answer)
                node = bad["proof"]["separate/exact"]
                for key in path[:-1]:
                    node = node[key]
                node[path[-1]] = replacement
                self.assertEqual(bad["targets"], self.mixed_answer["targets"])
                self.assertEqual(bad["request_sha256"], self.mixed_answer["request_sha256"])
                self.rejected(verify(self.mixed_request, bad), "STOP", expected)

    def test_target_and_four_proof_gate(self):
        wrong = deepcopy(self.mixed_answer)
        sid = self.mixed_request["active"][3]
        wrong["targets"][sid]["shares"] = False
        self.rejected(verify(self.mixed_request, wrong), "STOP", f"/targets/{sid}/shares")
        del wrong["proof"]["once/binary64"]
        self.rejected(verify(self.mixed_request, wrong), "UNKNOWN", "/proof")
        self.rejected(verify(self.mixed_request, None), "UNKNOWN", self.mixed_request["signal"])
        wrong = deepcopy(self.mixed_answer)
        wrong["targets"][sid]["shares"] = 1
        self.rejected(verify(self.mixed_request, wrong), "STOP", "/targets/")

    def test_proof_cannot_be_carried_between_requests(self):
        request = deepcopy(self.mixed_request)
        account = request["account"]
        account["nav_micro"] += 100_000_000
        account["cash_micro"] += 100_000_000
        self.rejected(verify(request, self.mixed_answer), "STOP", "/request_sha256")
        changed_hash = dict(self.mixed_answer, request_sha256=kit.digest(request))
        self.rejected(verify(request, changed_hash), "STOP", "/capital")

    def test_scope_and_snapshot_integrity(self):
        for changed in (dict(self.mixed_request, synthetic=1), dict(self.mixed_request, model="H"),
                        dict(self.mixed_request, year="2020"), dict(self.mixed_request, date="2021-02-01")):
            self.rejected(process(changed), "STOP", "request")
        bad = deepcopy(self.mixed_request)
        bad["forecast"]["ranks"][0][0] = 0.123456
        self.rejected(process(bad), "STOP", "/snapshot")
        bad = deepcopy(self.mixed_request)
        bad["matrix_sha256"]["once"] = "0" * 64
        self.rejected(process(bad), "STOP", "/snapshot")

    def test_closed_account_validation(self):
        bad = deepcopy(self.mixed_request)
        bad["account"]["nav_micro"] += 1
        self.rejected(process(bad), "STOP", "/nav_micro")
        bad = deepcopy(self.mixed_request)
        sid = next(iter(bad["account"]["stock"]))
        bad["account"]["marks_cents"][sid] += 1
        self.rejected(process(bad), "STOP", "/marks_cents")
        bad = deepcopy(self.mixed_request)
        bad["account"]["date"] = self.first["2019"]
        self.rejected(process(bad), "STOP", "/account")
        bad = deepcopy(self.mixed_request)
        bad["account"]["cash_micro"] = None
        self.rejected(process(bad), "UNKNOWN", "/cash_micro")

    def test_exact_hold_on_cap_and_different_integer_cells(self):
        origin = self.cases["2021"]["signals"][self.first["2021"]]["next_session"]
        caps = dict.fromkeys((self.mixed_request["active"][i] for i in (0, 1, 2, 15)), 1000)
        request = with_receivable(self.mixed_request, cash=60_000_000_000, origin=origin, stock=caps)
        from decision import cap_solution, issue_proof
        context, laws = build_context(request)
        capital, signs = cap_solution(context.current, context.capped)
        self.assertEqual(capital, 1)
        self.assertEqual(set(signs.values()), {0})
        self.assertEqual({context.current[sid] for sid in caps}, {CAP})
        proof = issue_proof(context, *laws["separate"], context.current)
        self.assertTrue(all(proof["positions"][sid]["subgradient"] == "0" for sid in caps))
        self.rejected(process(request), "UNKNOWN", "/targets/")

    def test_one_date_api_reads_only_bound_hashes(self):
        original = Path.read_bytes

        def guarded(path):
            if path != kit.BINDINGS:
                raise AssertionError(f"обращение к другому файлу из решения {path.name}")
            return original(path)

        with patch.object(Path, "read_bytes", guarded):
            answer = process(self.mixed_request)
            self.assertEqual(verify(self.mixed_request, answer), {"status": "OK"})
        self.assertFalse(any(name.endswith((".solver.search", ".solver.future", ".solve")) for name in sys.modules))

    def test_cash_transfer_and_thresholds_through_r83(self):
        probes, intervals, info = cash_experiment(self.cases["2021"])
        full = info["full_reserve_micro"]
        self.assertEqual(full, 19_399_318_050)
        self.assertEqual(info["mark_nominal_micro"] + info["limit_extra_micro"] + info["fee_micro"], full)
        self.assertEqual(len({row["cash_micro"] + row["rights_micro"] for row in probes}), 1)
        self.assertTrue(all(row["nav_micro"] == START_NAV for row in probes))
        self.assertTrue(all(row["sell_shares"] == 876 for row in probes))
        answers = {row["case"]: row for row in probes}
        self.assertEqual([answers["below_full"][f"buy_{i}"] for i in (1, 2, 3)], [348, 998, 498])
        self.assertEqual([answers["full"][f"buy_{i}"] for i in (1, 2, 3)], [349, 999, 499])
        self.assertEqual(answers["above_full"]["reserve_micro"], full)
        self.assertEqual([row["low_micro"] for row in intervals], [19_360_480_577, 19_379_899_314, full])

    def test_distinct_proven_targets_can_give_identical_packets(self):
        lower, higher = different_targets_same_packet(self.cases["2021"])
        self.assertEqual(set(lower["bought_targets"].values()), {999})
        self.assertEqual(set(higher["bought_targets"].values()), {1000})
        self.assertEqual(lower["packet"], higher["packet"])
        self.assertEqual(lower["packet"]["reserve_micro"], 84_025_200)


if __name__ == "__main__":
    unittest.main()
