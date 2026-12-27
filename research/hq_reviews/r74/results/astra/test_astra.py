"""Авторские проверки без годовых расчетов и входов портфеля"""

import csv
from fractions import Fraction as Q
import hashlib
import importlib.util
from itertools import product
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))
import adapter
import analysis_m04 as m
import run

START = 100_000_000_000
CUT = 75_000_000_000
BASE = (Q(1, 9), Q(4, 9), Q(4, 9))


def evaluate(values):
    return adapter.process({"op": "loss_limit", "terminal_micro": values})


def nine_losses(values):
    losses = [START-v for v, n in zip(values, (1, 4, 4)) for _ in range(n)]
    return sorted(losses)


def all_binary_completions(values):
    # Обе стороны порога исчерпывают возможные индикаторы пропуска
    return product(*[(CUT-1, CUT) if x is None else (x,) for x in values])


class Contract(unittest.TestCase):
    def test_isolated_load_json_and_purity(self):
        spec = importlib.util.spec_from_file_location("isolated_astra_r74", HERE/"adapter.py")
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        q = m.request([CUT-1, CUT, None])
        before, cwd = json.dumps(q), Path.cwd()
        with patch("builtins.open", side_effect=AssertionError), patch("io.open", side_effect=AssertionError):
            spec.loader.exec_module(module)
            answer = module.process(q)
        self.assertEqual(Path.cwd(), cwd)
        self.assertEqual(before, json.dumps(q))
        self.assertEqual(json.loads(json.dumps(answer)), dict(
            status="OK", verdict="FAIL", bad_mass="1/9", missing_mass="4/9",
            upper_mass="5/9", var95_micro=None, es95_micro=None))

    def test_validation(self):
        invalid = [None, [], {}, {"op": "risk"}]
        for values in (None, {}, "012", [], [START, START], [START]*4, (1, 2, 3)):
            invalid.append({"op": "loss_limit", "terminal_micro": values})
        for v in (False, True, 0.0, "0", -1, [], {}):
            invalid.append(m.request([None, 0, v]))
        for req in invalid:
            r = adapter.process(req)
            self.assertEqual(r["status"], "STOP")
            self.assertTrue(r["reason"])
        absent = adapter.process({"op": "loss_limit"})
        self.assertEqual(absent["status"], "UNKNOWN")
        self.assertTrue(absent["reason"])

    def test_exact_threshold_each_regime(self):
        for j, p in enumerate(BASE):
            for value in (CUT-1, CUT, CUT+1, 0, None):
                values = [value if i == j else CUT for i in range(3)]
                result = evaluate(values)
                self.assertEqual(result["status"], "OK")
                if value is None:
                    self.assertEqual(result["verdict"], "UNKNOWN")
                    self.assertEqual(result["missing_mass"], str(p))
                else:
                    breach = value < CUT
                    self.assertEqual(result["verdict"], "FAIL" if breach else "PASS")
                    self.assertEqual(result["bad_mass"], str(p) if breach else "0")
                    self.assertEqual(result["var95_micro"], START-min(value, CUT))

    def test_zero_is_not_missing(self):
        missing = evaluate([None]*3)
        self.assertEqual((missing["verdict"], missing["bad_mass"], missing["upper_mass"]),
                         ("UNKNOWN", "0", "1"))
        known = evaluate([0, None, None])
        self.assertEqual(known["verdict"], "FAIL")
        self.assertIsNone(known["var95_micro"])
        self.assertIsNone(known["es95_micro"])
        self.assertEqual(evaluate([0]*3)["es95_micro"], START)

    def test_full_measure_including_ties_and_gains(self):
        for values in product((0, CUT, CUT+1, START+1, 2**59), repeat=3):
            r = evaluate(list(values))
            ordered = nine_losses(values)
            # ceil(0,95 × 9) = 9, верхние 5% содержатся в последней девятой
            self.assertEqual(r["var95_micro"], ordered[8])
            self.assertEqual(r["es95_micro"], ordered[8])
            self.assertEqual(r["verdict"], "FAIL" if ordered[8] > START-CUT else "PASS")

    def test_all_patterns_by_completions(self):
        rows = m.classification()
        self.assertEqual(len({r["pattern"] for r in rows}), 64)
        n = 0
        for row in rows:
            values = [row[f"c{i}_micro"] for i in range(3)]
            probs = []
            for completion in all_binary_completions(values):
                n += 1
                losses = nine_losses(completion)
                probs.append(Q(sum(v > START-CUT for v in losses), 9))
            outcome = "FAIL" if min(probs) > Q(1, 20) else "PASS" if max(probs) <= Q(1, 20) else "UNKNOWN"
            self.assertEqual(row["verdict"], outcome)
            self.assertEqual((Q(row["bad_mass"]), Q(row["upper_mass"])), (min(probs), max(probs)))
            if None in values:
                self.assertIsNone(evaluate(values)["var95_micro"])
                self.assertIsNone(evaluate(values)["es95_micro"])
        self.assertEqual(n, 125)
        self.assertEqual(sum(r["point_status"] == "UNKNOWN" and r["verdict"] == "FAIL" for r in rows), 18)

    def test_left_quantile_cut(self):
        self.assertEqual(adapter.verdict(Q(1, 20), Q(1, 20)), "PASS")
        self.assertEqual(adapter.verdict(Q(1, 20), Q(1, 9)), "UNKNOWN")
        self.assertEqual(adapter.verdict(Q(1, 20)+Q(1, 10**15), 1), "FAIL")


class Variation(unittest.TestCase):
    def test_exact_minima(self):
        expected = {"{0}": 11, "{1}": 71, "{2}": 71, "{0,1}": 91,
                    "{0,2}": 91, "{1,2}": 151, "{0,1,2}": None}
        rows = m.variation()
        self.assertEqual(len(rows), len(expected))
        self.assertEqual({r["bad_set"] for r in rows}, set(expected))
        for r in rows:
            n = expected[r["bad_set"]]
            if n is None:
                self.assertEqual((r["status"], r["tv_min"]), ("UNREACHABLE", "INF"))
                self.assertIsNone(r["q0"])
                continue
            q = tuple(r[f"q{j}"] for j in range(3))
            self.assertEqual(sum(q), 1)
            self.assertGreater(min(q), 0)
            # В симплексе из трех компонент TV равно максимальному сдвигу одной координаты
            distance = max(abs(x-y) for x, y in zip(q, BASE))
            self.assertEqual(distance, Q(n, 180))
            self.assertEqual(distance, Q(r["tv_min"]))
            event = [j for j in range(3) if str(j) in r["bad_set"]]
            self.assertEqual(sum(q[j] for j in event), Q(1, 20))
            self.assertEqual(sum(BASE[j] for j in event) - distance, Q(1, 20))
        self.assertEqual(m.threshold_distance(frozenset()), (0, BASE))

    def test_sharp_endpoint_on_both_sides(self):
        for group in m.GROUPS[1:-1]:
            distance, q = m.threshold_distance(group)
            assert q is not None and distance is not None
            # При точном переносе квантиль лежит на пороге, чуть меньшего переноса не хватает
            near = tuple((x+999*y)/1000 for x, y in zip(BASE, q))
            self.assertEqual(sum(near), 1)
            self.assertEqual(m.mass(group, q), Q(1, 20))
            self.assertGreater(m.mass(group, near), Q(1, 20))
            self.assertEqual(sum(abs(v-w) for v, w in zip(BASE, near)), 2*distance*Q(999, 1000))

    def test_two_radii_from_all_completions(self):
        for row in m.classification():
            values = [row[f"c{i}_micro"] for i in range(3)]
            distances = []
            for complete in all_binary_completions(values):
                k = sum(x > START-CUT for x in nine_losses(complete))
                distances.append(None if k == 9 else max(Q(0), Q(k, 9)-Q(1, 20)))
            finite = [r for r in distances if r is not None]
            self.assertEqual(row["tv_remove_proof"], str(min(finite)) if finite else "INF")
            self.assertEqual(row["tv_exclude_all"], "INF" if None in distances else str(max(finite)))

    def test_missing_and_all_violating(self):
        for pattern, d0, d1 in (("LTU", "11/180", "91/180"), ("UUU", "0", "INF"),
                                ("LLL", "INF", "INF"), ("SSS", "0", "0"),
                                ("LUL", "91/180", "INF")):
            row = m.classify([m.CATEGORIES[c] for c in pattern])
            self.assertEqual((row["tv_remove_proof"], row["tv_exclude_all"]), (d0, d1))
        self.assertEqual(adapter.WEIGHTS, BASE)


class StopsAndOutput(unittest.TestCase):
    def test_global_conflict_suppresses_calculation(self):
        with patch.object(m, "process", wraps=adapter.process) as spy:
            rows = m.stops()
        self.assertEqual(spy.call_count, 12)
        failed = [r for r in rows if r["case"] == "GLOBAL_CONFLICT"]
        self.assertEqual(len(failed), 3)
        for r in failed:
            self.assertEqual(r["status"], "STOP")
            self.assertTrue(r["reason"])
            self.assertFalse(r["called"])
            self.assertIsNone(r["verdict"])
            self.assertIsNone(r["bad_mass"])

    def test_local_and_time(self):
        rows = {(r["case"], r["model"]): r for r in m.stops()}
        self.assertEqual(rows["LOCAL_B2", "B"]["verdict"], "FAIL")
        self.assertEqual(rows["LOCAL_B0", "B"]["verdict"], "UNKNOWN")
        for model in "HM":
            for case in ("LOCAL_B0", "LOCAL_B2"):
                self.assertEqual(rows[case, model]["verdict"], rows["COMPLETE", model]["verdict"])
        self.assertEqual([rows["CLOCK_AFTER_0", name]["verdict"] for name in "HBM"],
                         ["UNKNOWN", "FAIL", "UNKNOWN"])

    def test_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)/"repeat"
            run.main(ROOT, out)
            for record in (out/"sha256.txt").read_text().splitlines():
                sha, name = record.split("  ")
                self.assertEqual(hashlib.sha256((out/name).read_bytes()).hexdigest(), sha)
            info = json.loads((out/"summary.json").read_text())
            self.assertEqual(info["calendar"], dict(authorization="NOT_GRANTED", slots=126, used=0))
            self.assertEqual(info["classification"]["partial"], {"PASS": 0, "FAIL": 18, "UNKNOWN": 19})
            for filename, size in (("variation", 7), ("boundaries", 10), ("stops", 15), ("classification", 64)):
                with (out/(filename+".csv")).open() as f:
                    self.assertEqual(len(list(csv.DictReader(f))), size)
            ok = json.loads((out/"example.json").read_text())
            for item in [ok, *json.loads((out/"exceptions.json").read_text())]:
                self.assertEqual(adapter.process(item["request"]), item["response"])
            ElementTree.parse(out/"figure.svg")
            text = (out/"section.md").read_text()
            for item in ("11/180", "91/180", "21/40", "74 999,999999", "figure.svg"):
                self.assertIn(item, text)
            with self.assertRaises(FileExistsError):
                run.main(ROOT, out)


if __name__ == "__main__":
    unittest.main()
