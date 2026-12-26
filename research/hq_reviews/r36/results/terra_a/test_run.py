"""Проверки сборки на независимых искусственных состояниях"""

import copy
import json
import sys
import tempfile
import types
import unittest
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aggregate
import loader
import run

ROOT = Path(__file__).resolve().parents[5]


def r35_module():
    locked = loader.Locked(ROOT)
    module = types.ModuleType("r36_test_pinned_r35")
    exec(compile(locked.read(loader.R35), loader.R35, "exec"), module.__dict__)
    return module


def item(model, r35):
    q, s, limit = 2, Fraction(100), Fraction(95)
    needs = {name: r35.at_price(q, s, limit, s + delta)["min_k"] for name, delta in
             (("AT", Fraction(0)), ("BELOW", Fraction(-1, 100)), ("ABOVE", Fraction(1, 100)))}
    return {"model": model, "signal": "2020-02-28", "security_id": "TEST.ID", "symbol": "TEST",
            "Q": q, "S": s, "L": limit, "needs": needs, "authorization": "NOT_GRANTED"}


class BuildTests(unittest.TestCase):
    def test_nine_comparisons_and_witness_vectors(self):
        r35 = r35_module()
        rows = [item(model, r35) for model in ("H", "B", "M")]
        comparisons, vectors = run.build_tables(rows, r35)
        self.assertEqual(len(comparisons), 9)
        self.assertEqual(len(vectors), 36)
        self.assertTrue(all(x["min_total_k"] == x["sum_individual_min_k"] for x in comparisons))
        self.assertTrue(all(x["actual_first_price"] == x["actual_depth"] == x["actual_execution"] == x["actual_slippage"] == "UNKNOWN"
                            for x in comparisons + vectors))
        self.assertTrue(all(x["authorization"] == "NOT_GRANTED" for x in comparisons + vectors))

    def test_rejects_tampered_witness(self):
        r35 = r35_module()
        source = item("H", r35)
        positions = [{**source, "P": source["S"], "expected_min": source["needs"]["AT"]}]
        result = aggregate.solve(positions, r35)
        run.verify_solution(positions, result, r35)
        wrong = copy.deepcopy(result)
        wrong["previous_witness"]["allocation"]["TEST.ID"] += 1
        with self.assertRaises(loader.Stop):
            run.verify_solution(positions, wrong, r35)

    def test_exact_cap_and_depth_shortfall_are_separate(self):
        cases = {r["case"]: r for r in run.synthetic_cases(r35_module())}
        self.assertEqual((cases["EXACT_10_BPS"]["book_loss_bps"], cases["EXACT_10_BPS"]["min_total_k"]), (10, 0))
        self.assertEqual((cases["SHORT_ONE_SHARE"]["min_violations"], cases["SHORT_ONE_SHARE"]["max_violations"]), (0, 1))
        self.assertEqual((cases["SHORT_ONE_SHARE"]["quantities"], cases["SHORT_ONE_SHARE"]["assumed_depths"]),
                         ("TEST.A:2;TEST.B:1", "TEST.A:1;TEST.B:1"))
        self.assertEqual(cases["SHORT_ONE_SHARE"]["full_exit_status"], "NOT_PROVEN")
        self.assertEqual(cases["UNKNOWN_DEPTH"]["full_exit_status"], "UNKNOWN")
        self.assertEqual(cases["FULL_DEPTH_CONDITIONAL"]["full_exit_status"], "CONDITIONAL_WITHIN_10_BPS")

    def test_absent_input_stops_with_key_and_fe_unchanged(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "out"
            with self.assertRaises(loader.Stop):
                run.main(temp, out)
            status = json.loads((out / "summary.json").read_text())
            issue = (out / "issues.csv").read_text()
            self.assertEqual((status["code_status"], status["account_transition"]),
                             ("STOP", "STOP_FE_UNPROVED_DUE_PAYMENT"))
            self.assertIn(loader.LIMITS, issue)
            self.assertFalse((out / "comparison.csv").exists())
            self.assertFalse((out / "input_hashes.csv").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
