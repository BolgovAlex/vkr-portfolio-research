import csv
import json
import random
import tempfile
import unittest
from collections import Counter
from fractions import Fraction
from itertools import combinations, combinations_with_replacement, product
from math import ceil
from pathlib import Path

from api import coverage, joint, solve
from run import BASE, TABLES, calculate, read_incidence, verify_inputs, write_result
from study import COLUMNS


ROOT = Path(__file__).resolve().parents[5]


def _rows(points):
    return [dict(train_uses=train, current=current, issues=copies)
            for (train, current), copies in Counter(points).items()]


def _brute(points, percent):
    targets = tuple(ceil(Fraction(sum(point[axis] for point in points) * percent, 100)) for axis in (0, 1))
    for k in range(len(points) + 1):
        for selected in combinations(points, k):
            if all(sum(point[axis] for point in selected) >= targets[axis] for axis in (0, 1)):
                return k
    raise AssertionError("Все истории должны покрывать обе цели")


class CoverageTests(unittest.TestCase):
    def test_exact_on_all_small_histograms_with_two_axes(self):
        grid = tuple(product(range(3), repeat=2))
        for size in range(5):
            for points in combinations_with_replacement(grid, size):
                rows = _rows(points)
                for percent in (0, 25, 50, 80, 95, 100):
                    self.assertEqual(joint(rows, percent), _brute(points, percent), (points, percent))

    def test_exact_for_more_current_groups(self):
        cases = random.Random(119)
        for _ in range(120):
            points = [(cases.randrange(9), cases.randrange(9)) for _ in range(cases.randrange(1, 10))]
            percent = cases.choice((25, 50, 80, 95))
            self.assertEqual(joint(_rows(points), percent), _brute(points, percent), (points, percent))

    def test_marginal_minimum_requires_a_non_greedy_witness(self):
        answer = solve(_rows([(10, 0), (0, 10), (6, 6), (6, 6)]), 50)
        self.assertEqual(answer.marginal, (2, 2))
        self.assertEqual((answer.lower, answer.upper, answer.previous_caps), (2, 2, (10, 10)))
        self.assertEqual(answer.witness, {(6, 6): 2})
        self.assertEqual((answer.targets, answer.proof), ((11, 11), "GROUPED_PREFIX"))

    def test_joint_minimum_can_exceed_both_marginal_minima(self):
        answer = solve(_rows([(9, 0)] * 4 + [(1, 2)] * 4), 80)
        self.assertEqual((answer.marginal, answer.targets), ((4, 4), (32, 7)))
        self.assertEqual((answer.minimum, answer.proof, coverage(answer.witness)),
                         (8, "GROUPED_PREFIX", (40, 8)))

    def test_ties_prefer_current_and_accept_csv_strings(self):
        rows = [dict(train_uses="5", current="0", issues="2"), dict(train_uses="5", current="3", issues="2")]
        answer = solve(rows, "50")
        self.assertEqual((answer.minimum, answer.witness), (2, {(5, 3): 2}))
        self.assertEqual(solve(list(reversed(rows)), 50), answer)

    def test_zero_axes_and_very_large_multiplicities(self):
        self.assertEqual(joint([], 100), 0)
        self.assertEqual(joint(_rows([(0, 0)]), 100), 0)
        self.assertEqual(joint(_rows([(0, 3), (0, 3)]), 50), 1)
        self.assertEqual(joint(_rows([(3, 0), (3, 0)]), Fraction(200, 3)), 2)
        self.assertEqual(joint([dict(train_uses=7, current=3, issues=10**9)], 80), 800_000_000)

    def test_missing_and_invalid_fields(self):
        self.assertIsNone(joint(None, 80))
        self.assertIsNone(joint([dict(train_uses="UNKNOWN", current=1, issues=1)], 80))
        self.assertIsNone(joint(_rows([(1, 1)]), None))
        for row in (dict(train_uses=-1, current=0, issues=1), dict(train_uses=1, current=0, issues=True),
                    dict(train_uses=1, current=0)):
            with self.subTest(row=row), self.assertRaises(ValueError):
                joint([row], 80)
        for percent in (-1, 101, 80.0, False):
            with self.subTest(percent=percent), self.assertRaises(ValueError):
                joint(_rows([(1, 1)]), percent)
        with self.assertRaisesRegex(ValueError, "одного горизонта"):
            joint([dict(years=25, scenario=s, train_uses=1, current=1, issues=1) for s in ("P", "Q")], 80)


class PublishedDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables, cls.receipt = calculate(ROOT)

    def test_all_eight_minima_and_their_insufficiency_certificates(self):
        expected = {
            (25, "P"): 6300, (25, "Q"): 4915, (35, "P"): 7489, (35, "Q"): 5637,
            (40, "P"): 7739, (40, "Q"): 5859, (50, "P"): 7808, (50, "Q"): 5955,
        }
        got = {(r["years"], r["scenario"]): r["joint_minimum"] for r in self.receipt["joint"]}
        self.assertEqual(got, expected)
        for row in self.receipt["joint"]:
            self.assertEqual((row["joint_minimum"], row["lower_bound"], row["upper_bound"], row["proof"]),
                             (row["train_minimum"], row["train_minimum"], row["train_minimum"], "MARGINAL_BOUND"))
            self.assertLess(row["smaller_train_cap"], row["train_target"])
            self.assertGreaterEqual(row["witness_train"], row["train_target"])
            self.assertGreaterEqual(row["witness_current"], row["current_target"])

    def test_every_witness_class_exists_with_enough_histories(self):
        classes = {
            tuple(row[k] for k in COLUMNS[:-1]): row["issues"]
            for row in read_incidence(ROOT / BASE / "shared" / "incidence.csv")
        }
        sizes, train, current = Counter(), Counter(), Counter()
        seen = set()
        for row in self.tables[3]:
            key = tuple(row[k] for k in COLUMNS[:-1])
            self.assertNotIn(key, seen)
            seen.add(key)
            self.assertGreaterEqual(classes[key], row["selected_issues"])
            group = row["years"], row["scenario"]
            sizes[group] += row["selected_issues"]
            train[group] += row["train_uses"] * row["selected_issues"]
            current[group] += row["current"] * row["selected_issues"]
        for row in self.tables[2]:
            group = row["years"], row["scenario"]
            self.assertEqual((sizes[group], train[group], current[group]),
                             (row["upper_bound"], row["witness_train"], row["witness_current"]))

    def test_pair_union_and_twenty_percent_denominator(self):
        key = {(r["years"], r["scenario"]): r for r in self.tables[1]}
        p, q = key[25, "P"], key[25, "Q"]
        self.assertEqual((p["train_pairs"], p["train_uses"], p["current_pairs"], p["same_pairs"], p["union_pairs"]),
                         (12739, 677168, 4145, 4119, 12765))
        self.assertEqual((q["union_pairs"], q["histories_on_both_axes"], q["histories_with_shared_pair"]),
                         (7007, 3408, 3407))
        longest = key[50, "P"]
        self.assertEqual((longest["current_months"], longest["common_months"], longest["train_months"]),
                         (540, 530, 589))
        overlap = {(r["years"], r["scenario"], r["metric"]): r for r in self.tables[0]}
        train = overlap[25, "P", "train_uses"]
        self.assertEqual((train["histories"], train["histories_with_metric"], train["top20_histories"]),
                         (9373, 9350, 1874))
        self.assertEqual(train["top20_fraction"], Fraction(267494, 677168))
        self.assertEqual(overlap[25, "Q", "train_uses"]["minimum_50"], 3014)

    def test_structural_conflict_and_duplicate_class_stop(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "incidence.csv"
            row = (25, "P", 1, 1, 0, 0, 0, 1)
            for data in ([row, row], [(25, "P", 1, 61, 0, 0, 0, 1)], [(25, "P", 1, 1, 0, 0, 1, 1)]):
                with path.open("w", newline="", encoding="utf-8") as file:
                    csv.writer(file).writerows([COLUMNS, *data])
                with self.subTest(data=data), self.assertRaisesRegex(ValueError, "STOP"):
                    list(read_incidence(path))

    def test_files_keep_stop_and_unknown_and_verify_manifest_first(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / BASE).mkdir(parents=True)
            (root / BASE / "sol_1.sha256").write_text("different manifest\n")
            with self.assertRaisesRegex(ValueError, "STOP: опись"):
                verify_inputs(root)
            output = root / "result"
            write_result(ROOT, output)
            self.assertEqual({p.name for p in output.iterdir()}, {*TABLES, "summary.json", "section.md"})
            receipt = json.loads((output / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(receipt["limits"]["market_run"], "STOP")
            self.assertEqual(receipt["limits"]["number_of_provider_requests"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
