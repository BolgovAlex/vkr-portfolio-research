"""Авторские проверки точных границ по агрегатам."""

import csv
import gzip
import inspect
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from itertools import combinations
from pathlib import Path

from persistence import age_histories, spans
from run import MANIFEST, SOURCE, run
from study import analyze, build_bounds, classify, qualification_loss, read_series, training_rows


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]


def histories(fs, ks):
    """Перебор сохраненных одноэпизодных ключей без скрытых параметров."""
    traces = [(frozenset(range(fs[0])),)]
    new_id = fs[0]
    for f, keep in zip(fs[1:], ks, strict=True):
        new = frozenset(range(new_id, new_id + f - keep))
        traces = [
            (*trace, frozenset(subset) | new)
            for trace in traces for subset in combinations(sorted(trace[-1]), keep)
        ]
        new_id += f - keep
    return traces


def intersection(trace, start, end):
    return frozenset.intersection(*trace[start:end + 1])


def profile(trace):
    result = []
    prev = {}
    for members in trace:
        ages = {key: prev.get(key, -1) + 1 for key in members}
        cohort = {age: tuple(ages.values()).count(age) for age in set(ages.values())}
        result.append(cohort)
        prev = ages
    return result


class PersistenceTest(unittest.TestCase):
    def test_isolated_import_and_conventions(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "persistence.py"
            shutil.copyfile(HERE / path.name, path)
            script = """
import importlib.util
import sys
spec = importlib.util.spec_from_file_location('r110_persistence', sys.argv[1])
module = importlib.util.module_from_spec(spec)
before = tuple(sys.path)
spec.loader.exec_module(module)
assert tuple(sys.path) == before
assert module.spans([3,4,3],[2,3],2) == [None,None,(1,2)]
"""
            subprocess.run(
                [sys.executable, "-I", "-B", "-c", script, str(path)],
                cwd=temp, check=True, capture_output=True, text=True,
            )
        self.assertEqual(list(inspect.signature(spans).parameters), ["fs", "ks", "h"])

    def test_closed_endpoints_and_exact_zero(self):
        self.assertEqual(spans([3, 4, 3], [2, 3], 1), [None, (2, 2), (3, 3)])
        self.assertEqual(spans([3, 4, 3], [2, 3], 2), [None, None, (1, 2)])
        self.assertEqual(spans([0, 0], [0], 1), [None, (0, 0)])
        self.assertEqual(spans([1], [], 2), [None])
        self.assertEqual(spans([], [], 1), [])
        self.assertEqual(classify((8, 8), 8), "GUARANTEED")
        self.assertEqual(classify((0, 8), 8), "POSSIBLE_ONLY")
        self.assertEqual(classify((0, 7), 8), "EXCLUDED")
        self.assertEqual(classify(None, 8), "UNKNOWN")

    def test_missing_counts_restart_only_dependent_windows(self):
        fs = [3, 3, None, 2, 2, 2, 2]
        ks = [2, None, None, 1, 2, 0]
        self.assertEqual(spans(fs, ks, 2), [None] * 5 + [(1, 1), (0, 0)])
        self.assertEqual(spans([2] * 5, [1, None, 1, 1], 2), [None] * 4 + [(0, 1)])
        self.assertEqual(spans([0, None, 0], [0, None], 2), [None, None, None])

    def test_future_suffix_and_input_preservation(self):
        fs, ks = [2, 3, 2, 4, 3, 5], [1, 2, 2, 3, 1]
        saved_f, saved_k = fs.copy(), ks.copy()
        for h in (1, 2, 3):
            full = spans(fs, ks, h)
            for cut in range(1, len(fs) + 1):
                self.assertEqual(spans(fs[:cut], ks[:cut-1], h), full[:cut])
        self.assertEqual((fs, ks), (saved_f, saved_k))
        changed = spans(fs[:4] + [10, 5], ks[:3] + [0, 5], 2)
        self.assertEqual(changed[:4], spans(fs, ks, 2)[:4])

    def test_structural_conflicts_reject_with_value_error(self):
        for args in (
            ((3, 3), [1], 1), ([3, 3], (1,), 1), ([3, 3], [], 1), ([3], [0], 1),
            ([3, 3], [4], 1), ([None, 2], [3], 100), ([0, 2], [1], 1), ([3, 3], [-1], 1),
            ([True, 1], [1], 1), ([3, 3], [True], 1), ([3.0, 3], [0], 1),
            ([3, 3], [1], True), ([3, 3], [1], 0), ([3, 3], [1], None),
        ):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, "^STOP"):
                spans(*args)

    def test_exhaustive_small_intersections_and_simultaneous_witnesses(self):
        for fs, ks in (
            ([2] * 6, [1] * 5),
            ([3, 2, 3, 4, 3, 3], [2, 1, 3, 1, 2]),
            ([0, 2, 2, 0, 3, 3], [0, 1, 0, 0, 3]),
            ([2, 3, 3, 3, 3], [1, 3, 3, 3]),
        ):
            traces = histories(fs, ks)
            profiles = [profile(trace) for trace in traces]
            low, high = age_histories(fs, ks, False), age_histories(fs, ks, True)
            self.assertIn(low, profiles)
            self.assertIn(high, profiles)
            for h in range(1, len(fs)):
                for t in range(h, len(fs)):
                    counts = [len(intersection(trace, t-h, t)) for trace in traces]
                    self.assertEqual(spans(fs, ks, h)[t], (min(counts), max(counts)))
                    self.assertEqual(sum(n for a, n in low[t].items() if a >= h), min(counts))
                    self.assertEqual(sum(n for a, n in high[t].items() if a >= h), max(counts))

    def test_mixed_extrema_not_a_trajectory(self):
        fs, ks = [2] * 6, [1] * 5
        available = {
            tuple(len(intersection(trace, t-3, t)) for t in range(3, 6))
            for trace in histories(fs, ks)
        }
        self.assertIn((0, 0, 0), available)
        self.assertIn((1, 1, 1), available)
        self.assertNotIn((1, 0, 1), available)

    def test_completed_training_does_not_require_current_counts(self):
        fs, ks = [2] * 120 + [None], [2] * 119 + [None]
        current = training_rows(fs, ks, build_bounds(fs, ks))[-1]
        self.assertEqual(current["train_only"], (2, 2))
        self.assertIsNone(current["single"])
        self.assertIsNone(current["train_current"])
        self.assertIsNone(current["drop"])

    def test_exact_loss_of_adding_the_older_segment(self):
        for fs, ks in (([3] * 5, [2] * 4), ([2, 3, 3, 3, 3], [1, 3, 3, 3])):
            bounds = spans(fs, ks, 2)
            differences = [
                len(intersection(trace, 2, 4) - intersection(trace, 0, 4))
                for trace in histories(fs, ks)
            ]
            self.assertEqual(qualification_loss(fs, ks, 2, 4, bounds[2], bounds[4]),
                             (min(differences), max(differences)))


class SeriesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fs, cls.ks, cls.dates = read_series(REPO / SOURCE)
        cls.tables, cls.receipt = analyze(cls.fs, cls.ks)

    def test_archive_counts_and_training_comparison(self):
        self.assertEqual((len(self.fs), len(self.ks)), (600, 599))
        self.assertEqual((len(self.tables["spans"]), len(self.tables["windows"])), (1800, 36))
        row = next(r for r in self.tables["windows"] if (r["years"], r["h"], r["width"]) == (25, 60, 2000))
        self.assertEqual((row["guaranteed"], row["possible_only"], row["excluded"], row["unknown"]),
                         (0, 284, 16, 0))
        rows = [r for r in self.tables["training_windows"] if r["years"] == 25]
        self.assertEqual([r["guaranteed"] for r in rows], [218, 73, 72, 218, 73, 72])
        self.assertEqual([r["unknown"] for r in rows], [0, 0, 0, 60, 120, 120])
        self.assertEqual([r["known_full_years"] for r in rows], [25, 25, 25, 20, 15, 15])
        self.assertEqual(self.receipt["first_train_current_guarantee"], 528)
        self.assertEqual(self.receipt["sample_last"]["train_current"], (443, 2858))
        self.assertEqual(self.receipt["sample_last"]["drop"], (0, 1388))

    def test_right_edge_known_for_backward_history(self):
        self.assertEqual(self.dates[-1], "2021-11-30")
        self.assertEqual(self.receipt["last_feature"][60], (1831, 2993))
        cut = 300
        preview = spans(self.fs[:cut + 1], self.ks[:cut], 60)
        full = spans(self.fs, self.ks, 60)
        self.assertEqual(preview, full[:cut+1])
        self.assertEqual(len(self.tables["witnesses"]), 1200)

    def test_reproducible_outputs_and_unknown_when_series_missing(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            out = root / "whole"
            self.assertEqual(run(REPO, out), 0)
            with (out / "spans.csv").open(newline="", encoding="utf-8") as file:
                reader = csv.DictReader(file)
                self.assertEqual(reader.fieldnames, ["t", "h", "low", "high"])
                published = list(reader)
                self.assertEqual(len(published), 1800)
                self.assertEqual((published[0]["low"], published[0]["high"]), ("", ""))
            with gzip.open(out / "witnesses.csv.gz", "rt", encoding="utf-8") as file:
                self.assertEqual(len(list(csv.DictReader(file))), 1200)
            (root / MANIFEST.parent).mkdir(parents=True)
            shutil.copyfile(REPO / MANIFEST, root / MANIFEST)
            missing = root / "missing"
            self.assertEqual(run(root, missing), 2)
            result = json.loads((missing / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(result["status"], "UNKNOWN")
            self.assertFalse((missing / "spans.csv").exists())


if __name__ == "__main__":
    unittest.main()
