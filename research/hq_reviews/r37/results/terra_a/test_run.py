"""Проверки сборки на независимых искусственных состояниях"""

import copy
import itertools
import json
import sys
import tempfile
import types
import unittest
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import loader
import notional
import run

ROOT = Path(__file__).resolve().parents[5]


def prior_modules():
    locked = loader.Locked(ROOT)
    modules = []
    for name, path in (("test_r35", loader.R35), ("test_r36", loader.R36)):
        module = types.ModuleType(name)
        exec(compile(locked.read(path), path, "exec"), module.__dict__)
        modules.append(module)
    return modules


def item(model, identity, limit):
    return {"model": model, "signal": "2020-02-28", "security_id": identity, "symbol": identity,
            "Q": 1, "S": 10000, "L": limit, "authorization": "NOT_GRANTED"}


def synthetic_references(items, r35, r36):
    references = {}
    for model in ("H", "B", "M"):
        source = [p for p in items if p["model"] == model]
        for scenario, delta in (("AT", 0), ("BELOW", -1), ("ABOVE", 1)):
            cents = [{**p, "P": p["S"] + delta} for p in source]
            dollars = [{**p, "S": Fraction(p["S"], 100), "L": Fraction(p["L"], 100),
                        "P": Fraction(p["P"], 100)} for p in cents]
            solution = r36.solve(dollars, r35)
            count = boundary = 0
            for ks in itertools.product(*(range(p["Q"] + 1) for p in cents)):
                value = run.arithmetic(cents, {p["security_id"]: k for p, k in zip(cents, ks)})
                if value["book_pass"]:
                    count += 1
                    boundary += sum(ks) == solution["min_total_k"]
            references[(model, scenario)] = {"solution": solution, "source": {"feasible_vectors": str(count),
                                           "boundary_vectors": str(boundary)}}
    return references


class BuildTests(unittest.TestCase):
    def test_eighteen_boundaries_and_hidden_personal_loss(self):
        r35, r36 = prior_modules()
        items = [item("H", "TEST.H", 9500), item("M", "TEST.M", 9500),
                 item("B", "TEST.A", 9990), item("B", "TEST.B", 9990), item("B", "TEST.C", 9999)]
        references = synthetic_references(items, r35, r36)
        bounds, vectors, hidden = run.build_tables(items, references, r35)
        self.assertEqual(len(bounds), 18)
        self.assertEqual(len(hidden), 3)
        self.assertTrue(all("min_pass_k_sum" in x and "max_violation_k_sum" in x and "next_D_k_sum" in x for x in bounds))
        self.assertTrue(all(x["book_pass"] == "YES" and x["all_personal_pass"] == "NO" for x in hidden))
        self.assertEqual(sum(x["personal_pass"] == "NO" for x in hidden), 2)
        self.assertTrue(all(x["actual_first_price"] == x["actual_depth"] == x["actual_execution"] == x["actual_slippage"] == "UNKNOWN"
                            for x in bounds + vectors + hidden))
        self.assertTrue(all(x["authorization"] == "NOT_GRANTED" for x in bounds + vectors + hidden))

    def test_tampered_witness_is_rejected(self):
        r35, r36 = prior_modules()
        positions = [{**item("H", "TEST.H", 9500), "P": 10000}]
        usd = [{**p, "S": Fraction(p["S"], 100), "L": Fraction(p["L"], 100), "P": Fraction(p["P"], 100)} for p in positions]
        solution = r36.solve(usd, r35)
        reference = {"solution": solution, "source": {"feasible_vectors": "1", "boundary_vectors": "1"}}
        result = notional.analyze(positions, r35, reference_k=solution["min_total_k"])
        run.verify_result(positions, result, reference)
        wrong = copy.deepcopy(result)
        wrong["BOOK"]["min_pass"]["D_cents"] += 1
        with self.assertRaises(loader.Stop):
            run.verify_result(positions, wrong, reference)

    def test_same_notional_equality_no_pass_and_depth_shortfall(self):
        cases = {(row["case"], row["criterion"]): row for row in run.synthetic_cases(*prior_modules())}
        same = cases[("SAME_D_DIFFERENT_RESULT", "BOOK")]
        self.assertEqual((same["min_pass_D_cents"], same["max_violation_D_cents"], same["next_D_cents"]), (10000, 10000, 20000))
        self.assertEqual(cases[("EXACT_10_BPS_ALL_PASS", "BOOK")]["guarantee_status"], "ALL_D_PASS")
        self.assertEqual(cases[("NO_PASS", "BOOK")]["guarantee_status"], "NO_REACHABLE_GUARANTEE")
        self.assertEqual(cases[("SHORT_ONE_SHARE", "BOOK")]["full_execution_status"], "NOT_PROVEN")
        self.assertEqual(cases[("UNKNOWN_DEPTH", "BOOK")]["full_execution_status"], "UNKNOWN")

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
            self.assertFalse((out / "boundaries.csv").exists())
            self.assertFalse((out / "input_hashes.csv").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
