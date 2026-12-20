"""Проверки CLI на копиях подготовленных входов R21 Sol 1"""

import argparse
import csv
from fractions import Fraction
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


DECEMBER = "2019-12-31"
JANUARY = "2020-01-31"
CASES = ("separate/exact", "separate/binary64", "once/exact", "once/binary64")
INPUT_FILES = ("state.csv", "holdings.csv", "marks.csv", "forecast.json", "faces.json")
SCRIPT = Path(__file__).with_name("run.py").resolve()

# Проверяем фактические открытия данных отдельно от импорта Python-кода
AUDIT = """\
import json
import os
from pathlib import Path
import runpy
import sys

reads = set()

def observe(event, args):
    if event == "open":
        name, _, flags = args
        if not isinstance(name, int) and (flags & os.O_ACCMODE) == os.O_RDONLY:
            path = Path(os.fsdecode(name)).resolve()
            if path.suffix not in (".py", ".pyc", ".so", ".dylib", ".pyd"):
                reads.add(str(path))

sys.addaudithook(observe)
sys.argv = sys.argv[1:]
try:
    runpy.run_path(sys.argv[0], run_name="__main__")
finally:
    print(json.dumps(sorted(reads)))
"""


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        return reader.fieldnames, list(reader)


def write_csv(path, fields, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def read_json(path):
    return json.loads(path.read_bytes())


def write_json(path, value):
    path.write_text(json.dumps(value) + "\n", encoding="utf-8")


class SubmitTargetsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)

    def copy_signal(self, signal):
        source = self.prepared / signal
        target = self.work / signal
        target.mkdir()
        for name in INPUT_FILES:
            shutil.copyfile(source / name, target / name)
        return target

    def launch(self, source, tag, *, audit=False):
        output = self.work / tag
        command = [sys.executable, "-I", "-B"]
        if audit:
            command.extend(["-c", AUDIT])
        command.extend(map(str, (SCRIPT, source, output)))
        result = subprocess.run(command, cwd=self.work, capture_output=True, encoding="utf-8", timeout=30)
        return output, result

    def expect_failure(self, source, tag, status, key, reason=None):
        output, result = self.launch(source, tag)
        self.assertNotEqual(result.returncode, 0, (tag, result.stdout))
        self.assertTrue(result.stderr.startswith(status + " "), (tag, result.stderr))
        for item in key:
            self.assertIn(item, result.stderr)
        self.assertFalse((output / "targets.csv").exists())
        report = read_json(output / "diagnostics.json")
        self.assertEqual(report["status"], status)
        issues = [issue for issue in report["issues"] if issue["key"] == list(key)]
        self.assertTrue(issues, report["issues"])
        if reason is not None:
            self.assertTrue(any(reason in issue.get("reason", "") for issue in issues), issues)
        print(f"{tag} {result.stderr.strip()}")
        return report

    def remove_january_exit(self, source):
        _, marks = read_csv(source / "marks.csv")
        inactive = {row["security_id"] for row in marks if row["active"] == "0"}
        path = source / "holdings.csv"
        fields, positions = read_csv(path)
        removed = next(row for row in positions if row["security_id"] in inactive)
        self.assertGreater(Fraction(removed["held_shares"]), 0)
        write_csv(path, fields, [row for row in positions if row != removed])
        return removed

    def test_nav_disagreement(self):
        source = self.copy_signal(DECEMBER)
        path = source / "state.csv"
        fields, rows = read_csv(path)
        rows[0]["nav_usd"] = str(Fraction(rows[0]["nav_usd"]) + 1)
        write_csv(path, fields, rows)
        self.expect_failure(source, "bad_nav", "STOP", ("M", DECEMBER), "NAV")

    def test_removed_january_exit_breaks_nav(self):
        source = self.copy_signal(JANUARY)
        self.remove_january_exit(source)
        self.expect_failure(source, "missing_exit", "STOP", ("M", JANUARY), "NAV")

    def test_removed_january_exit_with_compensated_nav_keeps_key_conflict(self):
        source = self.copy_signal(JANUARY)
        removed = self.remove_january_exit(source)
        path = source / "state.csv"
        fields, rows = read_csv(path)
        compensation = Fraction(removed["held_shares"]) * Fraction(removed["mark_usd"])
        rows[0]["settled_usd"] = str(Fraction(rows[0]["settled_usd"]) + compensation)
        write_csv(path, fields, rows)
        self.expect_failure(source, "compensated_exit", "STOP", ("M", JANUARY, removed["security_id"]))

    def test_removed_active_zero_still_requires_position(self):
        source = self.copy_signal(DECEMBER)
        path = source / "holdings.csv"
        fields, rows = read_csv(path)
        removed = next(row for row in rows if Fraction(row["held_shares"]) == 0)
        write_csv(path, fields, [row for row in rows if row != removed])
        self.expect_failure(source, "missing_active", "STOP", ("M", DECEMBER, removed["security_id"]))

    def test_reversed_face_direction_in_all_four_cases(self):
        source = self.copy_signal(JANUARY)
        path = source / "faces.json"
        face = read_json(path)
        labels = face["positions"][CASES[0]]
        _, holdings = read_csv(source / "holdings.csv")
        sid = next(row["security_id"] for row in holdings
                   if Fraction(row["held_shares"]) > 0 and labels[row["security_id"]] == "buy")
        for case in CASES:
            self.assertEqual(face["positions"][case][sid], "buy")
            face["positions"][case][sid] = "sell"
        write_json(path, face)
        report = self.expect_failure(source, "wrong_side", "UNKNOWN", ("M", JANUARY))
        self.assertEqual(set(report["cases"]), set(CASES))
        self.assertEqual(tuple(dict.fromkeys(issue["case"] for issue in report["issues"])), CASES)
        self.assertTrue(any(issue["check"] == "trade_sign" and issue["key"] == ["M", JANUARY, sid]
                            for issue in report["issues"]), report["issues"])

    def test_missing_face_label_and_missing_representation(self):
        for tag, remove_case in (("face_label", False), ("representation", True)):
            with self.subTest(tag=tag):
                source = self.copy_signal(DECEMBER)
                path = source / "faces.json"
                face = read_json(path)
                key = "M", DECEMBER
                if remove_case:
                    del face["positions"][CASES[-1]]
                else:
                    labels = face["positions"][CASES[-1]]
                    sid = next(iter(labels))
                    del labels[sid]
                    key = *key, sid
                write_json(path, face)
                self.expect_failure(source, tag, "UNKNOWN", key)
                shutil.rmtree(source)

    def test_late_training_or_future_interval(self):
        for tag, late_training in (("late_training", True), ("future_interval", False)):
            with self.subTest(tag=tag):
                source = self.copy_signal(DECEMBER)
                path = source / "forecast.json"
                doc = read_json(path)
                if late_training:
                    doc["last_train_exit"] = doc["signal"]
                    reason = "обучен"
                else:
                    doc["intervals"][-1][-1] = doc["signal"]
                    reason = "интервал"
                write_json(path, doc)
                self.expect_failure(source, tag, "STOP", ("M", DECEMBER), reason)
                shutil.rmtree(source)

    def test_permuted_forecast_ids(self):
        source = self.copy_signal(DECEMBER)
        path = source / "forecast.json"
        doc = read_json(path)
        doc["ids"][0], doc["ids"][1] = doc["ids"][1], doc["ids"][0]
        write_json(path, doc)
        self.expect_failure(source, "wrong_ids", "STOP", ("M", DECEMBER), "порядок ids")

    def test_december_ignores_poisoned_or_absent_future_and_reads_only_five_files(self):
        source = self.copy_signal(DECEMBER)
        future = self.copy_signal(JANUARY)
        ordinary, result = self.launch(source, "ordinary")
        self.assertEqual(result.returncode, 0, result.stderr)
        (future / "forecast.json").write_text("ошибка в будущем\n", encoding="utf-8")
        (self.work / "archive_fills.csv").write_text("подмена недоступного файла\n", encoding="utf-8")
        poisoned, result = self.launch(source, "poisoned", audit=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        reads = json.loads(result.stdout.splitlines()[-1])
        self.assertEqual(set(reads), {str((source / name).resolve()) for name in INPUT_FILES})
        shutil.rmtree(future)
        isolated, result = self.launch(source, "isolated")
        self.assertEqual(result.returncode, 0, result.stderr)
        for name in ("targets.csv", "diagnostics.json"):
            expected = (ordinary / name).read_bytes()
            self.assertEqual(expected, (poisoned / name).read_bytes(), name)
            self.assertEqual(expected, (isolated / name).read_bytes(), name)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("prepared", type=Path)
    cli.add_argument("-v", "--verbose", action="store_true")
    args = cli.parse_args()
    SubmitTargetsTests.prepared = args.prepared.resolve()
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(SubmitTargetsTests)
    result = unittest.TextTestRunner(verbosity=2 if args.verbose else 1).run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
