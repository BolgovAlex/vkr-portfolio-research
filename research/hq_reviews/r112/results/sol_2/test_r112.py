"""Авторские проверки изоляции, границ времени и полного расчета R112."""

import builtins
import csv
import gzip
from importlib.util import module_from_spec, spec_from_file_location
import inspect
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


ROLE = Path(__file__).resolve().parent
REPO = ROLE.parents[4]


def load(name):
    spec = spec_from_file_location(name, ROLE / f"{name}.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


api = load("lookup")
run = load("run")
QUERY = (425, "FIRST", 6, 0, 1)
FRAME_FILES = ("thresholds.csv.gz", "pairs.csv.gz", "spread.csv.gz")
EXPECTED_FIELDS = ("t", "group", "k", "i", "j", "signal", "cutoff", "key_i", "key_j",
                   "threshold_i", "threshold_j", "prob", "spread")


def write_csv(path, fields, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "wt", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def short_frame(root, through):
    source = REPO / api.TASK / "frame"
    dest = root / api.TASK / "frame"
    for name in FRAME_FILES:
        with gzip.open(source / name, "rt", encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            rows = [row for row in reader if int(row["t"]) <= through]
            write_csv(dest / name, reader.fieldnames, rows)


class LookupTests(unittest.TestCase):
    def test_exact_api_and_request_errors_precede_io(self):
        params = inspect.signature(api.lookup).parameters
        self.assertEqual(tuple(params), ("root", "t", "group", "k", "i", "j", "evaluate"))
        self.assertEqual(params["evaluate"].kind, inspect.Parameter.KEYWORD_ONLY)
        self.assertIs(params["evaluate"].default, False)
        trials = (
            ((424, "FIRST", 6, 0, 1), "UNKNOWN сигнал"),
            ((600, "LAST", 6, 0, 1), "UNKNOWN сигнал"),
            ((425, "FULL", 6, 0, 1), "STOP group"),
            ((425, "FIRST", 5, 0, 1), "STOP k"),
            ((425, "FIRST", 6, 1, 0), "STOP требуются столбцы"),
            ((425, "FIRST", 6, 0, 16), "STOP требуются столбцы"),
            ((425, "FIRST", 6, False, 1), "STOP требуются столбцы"),
        )
        with patch.object(api, "read_frame", side_effect=AssertionError("Лишний вход")):
            for args, reason in trials:
                with self.subTest(args=args), self.assertRaisesRegex(ValueError, reason):
                    api.lookup(REPO, *args)
            with self.assertRaisesRegex(ValueError, "STOP root"):
                api.lookup(REPO, *QUERY, evaluate=1)

    def test_default_reads_exactly_three_frame_files(self):
        originals = builtins.open
        allowed = {REPO / api.TASK / "frame" / name for name in FRAME_FILES}
        visited = []

        def observed(file, *args, **kwargs):
            path = Path(file)
            if path not in allowed:
                raise AssertionError(f"Недопустимый вход {path.name}")
            visited.append(path)
            return originals(file, *args, **kwargs)

        with patch("builtins.open", side_effect=observed), patch.object(
            api, "read_outcomes", side_effect=AssertionError("Лишний запрос исходов")
        ):
            answer = api.lookup(REPO, *QUERY)
        self.assertEqual(set(visited), allowed)
        self.assertEqual(len(visited), 3)
        self.assertEqual(tuple(answer), EXPECTED_FIELDS)
        self.assertEqual(answer["prob"], {"SYNC": 2 / 60, "SHIFT": 0.0, "SORT": 0.10, "IND": 0.01})
        self.assertEqual(answer["signal"], "2007-05-31")
        self.assertEqual(answer["cutoff"], "2007-05-31T23:00:00+00:00")

    def test_levels_share_spread_and_return_exact_different_probabilities(self):
        views = [api.lookup(REPO, 425, "FIRST", k, 0, 1) for k in api.LEVELS]
        self.assertEqual([view["prob"]["IND"] for view in views], [9 / 3600, 36 / 3600, 144 / 3600])
        self.assertEqual(views[0]["spread"], views[1]["spread"])
        self.assertEqual(views[1]["spread"], views[2]["spread"])
        self.assertLess(views[0]["threshold_i"], views[1]["threshold_i"])
        self.assertLess(views[1]["threshold_i"], views[2]["threshold_i"])

    def test_cli_with_shared_absent_and_future_forecasts_removed(self):
        command = [sys.executable, "-I", "-B", str(ROLE / "lookup.py"),
                   "--t", "425", "--group", "FIRST", "--k", "6", "--i", "0", "--j", "1"]
        base_path = REPO / api.TASK / "frame"
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            dest = root / api.TASK / "frame"
            dest.mkdir(parents=True)
            for name in FRAME_FILES:
                shutil.copyfile(base_path / name, dest / name)
            self.assertFalse((root / api.TASK / "shared").exists())
            full = subprocess.check_output(command, cwd=REPO)
            self.assertEqual(subprocess.check_output(command, cwd=root), full)
            short_frame(root, 425)
            self.assertEqual(subprocess.check_output(command, cwd=root), full)
            checked = subprocess.run(command + ["--evaluate"], cwd=root, capture_output=True, check=False)
            self.assertEqual(checked.returncode, 2)
            self.assertEqual(json.loads(checked.stdout)["status"], "UNKNOWN")
            available = json.loads(subprocess.check_output(command + ["--evaluate"], cwd=REPO))
            self.assertIn("result", available)
            self.assertEqual({field: available[field] for field in EXPECTED_FIELDS}, json.loads(full))

    def test_later_slice_missing_is_unknown_without_neighbour(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            short_frame(root, 425)
            with self.assertRaisesRegex(ValueError, "UNKNOWN неполный прогноз t=426"):
                api.lookup(root, 426, "FIRST", 6, 0, 1)

    def test_real_example_mutation_changes_only_evaluation(self):
        original = api.lookup(REPO, *QUERY, evaluate=True)
        pair_keys = {original["key_i"], original["key_j"]}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            short_frame(root, 425)
            source = REPO / api.TASK / "shared/outcomes.csv"
            target = root / api.TASK / "shared/outcomes.csv"
            with source.open(encoding="utf-8", newline="") as stream:
                rows = [row for row in csv.DictReader(stream) if row["t"] == "425" and row["key"] in pair_keys]
            baseline = {field: original[field] for field in EXPECTED_FIELDS}
            self.assertEqual(api.lookup(root, *QUERY), baseline)
            self.assertEqual(len(rows), 2)
            mutated = next(row for row in rows if row["key"] == original["key_i"])
            mutated["value"] = str(original["threshold_i"])
            write_csv(target, api.OUTCOMES, rows)
            self.assertEqual(api.lookup(root, *QUERY), baseline)
            result = api.lookup(root, *QUERY, evaluate=True).pop("result")
            self.assertEqual(result["value_i"], original["threshold_i"])
            self.assertEqual(result["bit_i"], 1)
            self.assertEqual(result["value_j"], original["result"]["value_j"])
            self.assertNotEqual(result["absolute"], original["result"]["absolute"])

            mutated.update(state="VALUE", value="")
            write_csv(target, api.OUTCOMES, rows)
            absent = api.lookup(root, *QUERY, evaluate=True).pop("result")
            self.assertEqual(absent, dict(value_i=None, value_j=result["value_j"], bit_i=None, bit_j=0,
                                          pair=None, absolute=None, reason="i=VALUE"))
            write_csv(target, api.OUTCOMES, [row for row in rows if row is not mutated])
            self.assertEqual(api.lookup(root, *QUERY, evaluate=True)["result"], dict(absent, reason="i=NO_ROW"))
            self.assertEqual(api.lookup(root, *QUERY), baseline)

    def test_small_case_counts_equality_and_one_in_shared_event(self):
        query = {"t": 425, "key_i": "X00", "key_j": "X01", "threshold_i": -0.10, "threshold_j": -0.05}
        values = {(425, "X00"): api.Outcome(-0.10, "KNOWN"), (425, "X01"): api.Outcome(-0.25, "KNOWN")}
        observed = api.evaluated(query, values)
        self.assertEqual((observed["bit_i"], observed["bit_j"], observed["pair"]), (1, 1, 1))
        self.assertAlmostEqual(observed["absolute"], 0.15)
        self.assertEqual(observed["reason"], "")
        unknown = api.evaluated(query, {(425, "X00"): api.Outcome(None, "END")})
        self.assertEqual(unknown, dict(value_i=None, value_j=None, bit_i=None, bit_j=None,
                                       pair=None, absolute=None, reason="i=END, j=NO_ROW"))

    def test_known_structure_checks_and_terminal_outcome(self):
        row = dict(t=599, key="X00", end_expected="2021-12-31", end="2021-12-31",
                   available="2021-12-31T22:00:00+00:00", source="observed_saved_snapshot_proxy",
                   state="KNOWN", value="0")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / api.TASK / "shared/outcomes.csv"
            write_csv(path, api.OUTCOMES, [row])
            self.assertEqual(api.read_outcomes(root)[599, "X00"], api.Outcome(0.0, "KNOWN"))
            trials = (
                ("end", "2021-12-30"),
                ("available", "2021-12-31T16:00:00-05:00"),
                ("available", "2022-01-01T00:00:00Z"),
                ("available", "2021-12-31T22:00:00"),
                ("source", "invalid_quote_or_source"),
                ("value", "nan"),
                ("state", "NO_ROW"),
            )
            for field, raw in trials:
                write_csv(path, api.OUTCOMES, [dict(row, **{field: raw})])
                with self.subTest(field=field, raw=raw), self.assertRaisesRegex(ValueError, "STOP"):
                    api.read_outcomes(root)
            write_csv(path, api.OUTCOMES, [row, row])
            with self.assertRaisesRegex(ValueError, "STOP .*/duplicate"):
                api.read_outcomes(root)
        observed = api.lookup(REPO, 599, "LAST", 6, 0, 1, evaluate=True)
        self.assertIsNotNone(observed["result"]["pair"])


class PublishedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables, cls.summary, cls.views = run.calculate(REPO)

    def test_examples_all_dates_and_denominator_per_case(self):
        cases = self.tables["examples"]
        self.assertEqual(len(cases), 350)
        self.assertEqual(tuple(cases[0]), ("t", "group", "i", "j", "known_pairs", "sync", "ind", "pair", "absolute"))
        self.assertEqual({(row["t"], row["group"]) for row in cases},
                         {(t, g) for t in range(425, 600) for g in api.GROUPS})
        self.assertEqual({(row["i"], row["j"]) for row in cases}, {(0, 1)})
        self.assertEqual(cases[0]["known_pairs"], 120)
        self.assertLess(min(row["known_pairs"] for row in cases), 120)
        self.assertEqual(self.summary["inputs"]["outcome_states"], {"KNOWN": 5575, "STATUS": 16})
        self.assertEqual(self.summary["market_admission"], "STOP")
        self.assertEqual(self.summary["market_result"], "UNKNOWN")

    def test_exact_gaps_and_all_achieving_examples(self):
        expectations = {
            "FIRST": (20866, 17788, 3212, 70, 92, 1, (446, 2, 9)),
            "LAST": (20896, 18899, 2101, 53, 77, 3, (443, 9, 12)),
        }
        total = 0
        for group, values in expectations.items():
            report = self.summary["groups"][group]
            self.assertEqual(report["checked_pairs"], 21000)
            self.assertEqual(report["equal"], 0)
            self.assertEqual(report["threshold_hit_counts"], {6: 2800})
            self.assertEqual(report["independent_numerators"], {36: 21000})
            self.assertEqual(report["max_abs_numerator"], 264)
            self.assertEqual(report["max_abs_diff"], 264 / 3600)
            fields = ("known_pairs", "sync_higher", "sync_lower", "maximum_dates",
                      "maximum_pairs", "maximum_joint_events")
            self.assertEqual(tuple(report[field] for field in fields), values[:-1])
            top = report["first_maximum"]
            self.assertEqual((top["t"], top["i"], top["j"]), values[-1])
            total += report["maximum_pairs"]
        self.assertEqual(len(self.tables["maxima"]), total)
        self.assertTrue(all(row["checked_pairs"] == row["equal"] + row["sync_higher"] + row["sync_lower"]
                            for row in self.tables["differences"]))


if __name__ == "__main__":
    unittest.main()
