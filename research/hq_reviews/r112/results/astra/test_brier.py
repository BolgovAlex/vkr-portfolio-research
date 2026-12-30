"""Проверки формулы, совместной достижимости и опубликованного состава"""

from fractions import Fraction
import importlib.util
from itertools import combinations, product
from pathlib import Path
import unittest


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
spec = importlib.util.spec_from_file_location("astra_run", HERE / "run.py")
if spec is None or spec.loader is None:
    raise ImportError("run.py")
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)
brier = run.load("brier")
D = 3600


def brute(p, q, observed):
    """Прямые квадраты для каждого заполнения, без линейного преобразования"""
    pairs = list(combinations(range(len(observed)), 2))
    results = []
    for vector in product(*[(0, 1) if b is None else (b,) for b in observed]):
        loss = 0
        for (i, j), a, b in zip(pairs, p, q, strict=True):
            target = D if vector[i] == vector[j] == 1 else 0
            loss += (a-target)**2 - (b-target)**2
        results.append((loss, list(vector)))
    lower, left = min(results)
    opposite, right = min((-loss, bits) for loss, bits in results)
    return lower, -opposite, left, right


def attainable(p, q, observed, upper, keep_zero):
    """Можно ли одновременно выполнить требования всех свободных пар"""
    marked = {i for i, b in enumerate(observed) if b == 1}
    zeros = []
    for (i, j), x, y in zip(combinations(range(len(observed)), 2), p, q, strict=True):
        endpoints = observed[i], observed[j]
        if x == y or None not in endpoints or (keep_zero and 0 in endpoints):
            continue
        if (x < y) == upper:
            marked.update((i, j))
        else:
            zeros.append((i, j))
    return (all(observed[i] != 0 for i in marked)
            and all(i not in marked or j not in marked for i, j in zeros))


class BoundsTests(unittest.TestCase):
    def test_conflicting_assignments(self):
        p, q, obs = [D, 0, 0], [0, 0, D], [1, None, 1]
        self.assertEqual(brier.bounds(p, q, obs), (0, 0, [1, 0, 1], [1, 0, 1]))
        free = brier.relaxed(p, q, obs)
        for mode in ("local", "free"):
            self.assertEqual((free[mode+"_lo"], free[mode+"_hi"]), (-2*D**2, 2*D**2))
        self.assertEqual(obs, [1, None, 1])

    def test_known_zero_partner(self):
        inputs = [D], [0], [None, 0]
        self.assertEqual(brier.bounds(*inputs), (D**2, D**2, [0, 0], [0, 0]))
        r = brier.relaxed(*inputs)
        self.assertEqual((r["known_pairs"], r["known_delta"], r["fixed_zero"]), (0, 0, 1))
        self.assertEqual((r["local_lo"], r["free_lo"]), (D**2, -D**2))

    def test_lexicographic_tie_and_quadratic(self):
        self.assertEqual(brier.bounds([0], [D], [None, None]), (-D**2, D**2, [0, 0], [1, 1]))
        lo, hi, left, right = brier.bounds([36]*120, [36]*120, [None]*16)
        self.assertEqual((lo, hi, left, right), (0, 0, [0]*16, [0]*16))
        self.assertIsNot(left, right)

    def test_small_complete_coverage(self):
        for n in range(2, 6):
            p = [(i*613+j*367) % 3601 for i, j in combinations(range(n), 2)]
            q = p[::-1]
            for obs in product([None, 0, 1], repeat=n):
                args = p, q, list(obs)
                actual = brier.bounds(*args)
                self.assertEqual(actual, brute(*args))
                relax = brier.relaxed(*args)
                for mode in ("free", "local"):
                    for i, edge in enumerate(("_lo", "_hi")):
                        self.assertEqual(actual[i] == relax[mode+edge],
                                         attainable(*args, i == 1, mode == "local"))

    def test_invalid_input(self):
        for bits in (None, 3, (), [], [0], [1]*17, [0, False], [0.0, 1], [2, 1], [1, "0"]):
            with self.assertRaises(ValueError):
                brier.bounds([1], [2], bits)
        for bad in (None, (1,), [], [0, 1], [True], [-1], [3601], [0.0], ["1"]):
            for x, y in ((bad, [2]), ([2], bad)):
                with self.assertRaises(ValueError):
                    brier.bounds(x, y, [0, 1])

    def test_sign_with_equality(self):
        cases = {(-2, -1): "NEGATIVE", (-1, 0): "NONPOSITIVE", (0, 0): "ZERO",
                 (0, 2): "NONNEGATIVE", (1, 2): "POSITIVE", (-2, 2): "AMBIGUOUS"}
        for bounds, status in cases.items():
            self.assertEqual(run.verdict(*bounds), status)
        with self.assertRaises(ValueError):
            run.verdict(1, -1)

    def test_threshold_and_missing(self):
        columns = {i: (str(i), .02, 6) for i in range(16)}
        values = {(1, str(i)): v for i, v in enumerate([.02, .02001, None, .01]*4)}
        self.assertEqual(run.bits_for(1, columns, values), [1, 0, None, 1]*4)

    def test_availability(self):
        end = "2021-12-31"
        obs = dict(end_expected=end, end=end, available=end+"T21:00:00.001Z",
                   state="KNOWN", source="observed_archive_proxy", value="0")
        self.assertEqual(run.observation(obs, end), 0)
        self.assertIsNone(run.observation(dict(obs, state="STATUS", value=""), end))
        for change in (dict(available=end+"T21:00:00Z"), dict(available="2022-01-01T00:00:00Z"),
                       dict(available=end+"T23:00:00"), dict(source="quarantine"),
                       dict(end="2021-12-30"), dict(state="VALUE"), dict(value="nan")):
            with self.assertRaises(ValueError):
                run.observation({**obs, **change}, end)


class PanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables, cls.info = run.calculate(ROOT)

    def test_all_vectors_and_relaxations(self):
        _, slots, pairs, outcomes, _ = run.inputs(ROOT / run.REVIEW)
        self.assertEqual(len(self.tables["bounds"]), 3150)
        checked = set()
        for row, diag in zip(self.tables["bounds"], self.tables["relaxation"], strict=True):
            key = row["t"], row["group"], row["k"]
            other = row["other"]
            self.assertNotIn((*key, other), checked)
            checked.add((*key, other))
            obs = []
            for slot in range(16):
                identity, threshold, _ = slots[key][slot]
                value = outcomes[row["t"], identity]
                obs.append(None if value is None else int(value <= threshold))
            p, q = [], []
            count = delta = 0
            for i, j in sorted(pairs[key]):
                forecast = pairs[key][i, j]
                p.append(forecast["SYNC"])
                q.append(forecast[other])
                if obs[i] is not None and obs[j] is not None:
                    count += 1
                    target = D if obs[i] and obs[j] else 0
                    delta += (p[-1]-target)**2 - (q[-1]-target)**2
            self.assertEqual((row["known_pairs"], row["known_delta"]), (count, delta))
            self.assertEqual((row["lo"], row["hi"], list(map(int,row["arglo"])),
                              list(map(int,row["arghi"]))), brute(p, q, obs))
            if None in obs:
                for mode in ("local", "free"):
                    for edge in ("lo", "hi"):
                        self.assertEqual(row[edge] == diag[mode+"_"+edge],
                                         attainable(p, q, obs, edge == "hi", mode == "local"))

    def test_coverage_means_and_events(self):
        self.assertEqual((self.info["known"], self.info["unknown"]), (5575, 16))
        self.assertEqual(self.info["example"]["delta"], 13104)
        self.assertEqual(len(self.tables["comparisons"]), 18)
        for r in self.tables["comparisons"]:
            count = 20866 if r["group"] == "FIRST" else 20896
            self.assertEqual((r["pairs"], r["known_pairs"]), (21000, count))
            self.assertEqual(r["known_mean"], Fraction(r["known_delta"], count*D**2))
            self.assertEqual(r["lower"], Fraction(r["lo"], 21000*D**2))
            self.assertEqual(r["upper"], Fraction(r["hi"], 21000*D**2))
            self.assertEqual(sum(r[k] for k in ("negative", "positive", "zero", "ambiguous",
                                                "nonpositive", "nonnegative")), 175)
            if (r["k"], r["other"]) == (6, "IND"):
                self.assertLess(r["hi"], 0)
                sizes = self.info["by_group"][r["group"]]
                self.assertEqual(sizes["joint_delta"] + sizes["rest_delta"], r["known_delta"])
                self.assertEqual(sizes["joint"]+sizes["rest"], count)
                self.assertLess(sizes["joint_delta"], 0)
                self.assertGreater(sizes["rest_delta"], 0)
            if (r["group"], r["k"], r["other"]) == ("LAST", 3, "SHIFT"):
                self.assertEqual((r["status"], r["free_status"]), ("POSITIVE", "AMBIGUOUS"))

    def test_each_omission(self):
        self.assertEqual(len(self.tables["exclusions"]), 350)
        for g, changed in (("FIRST", [441, 444]), ("LAST", [])):
            all_rows = [r for r in self.tables["bounds"]
                        if (r["group"], r["k"], r["other"]) == (g, 6, "IND")]
            cases = [v for v in self.tables["exclusions"] if v["group"] == g]
            self.assertEqual([v["omitted"] for v in cases], list(range(425, 600)))
            self.assertEqual([v["omitted"] for v in cases if v["changed"]], changed)
            for case in cases:
                kept = [v for v in all_rows if v["t"] != case["omitted"]]
                self.assertEqual(len(kept), 174)
                for edge, result in (("lo", "lower"), ("hi", "upper")):
                    self.assertEqual(case[result],
                                     Fraction(sum(v[edge] for v in kept), 174*120*D**2))
                self.assertEqual(case["status"], "POSITIVE" if case["omitted"] in changed
                                 else "NEGATIVE")
