"""Проверки выбора грани и сертификата на искусственных входах"""

import csv
from datetime import date, timedelta
from fractions import Fraction
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


MODULE = Path(__file__).resolve().parent
EARLY = date(2024, 6, 3)
LATE = date(2024, 7, 3)
NAMES = tuple(f"SYNTH.{index:02d}" for index in range(16))
CHANGING, HOLDING = NAMES[:2]
EXIT = "SYNTH.EXIT"
CASES = ("separate/exact", "separate/binary64", "once/exact", "once/binary64")
INPUT_FILES = {"state.csv", "holdings.csv", "marks.csv", "forecast.json"}
OUTPUT_FILES = ("candidates.json", "certificates.json", "targets.csv")
EXPECTED_HEADER = ("model", "signal", "security_id", "rule_status", "target_shares")
FEE = Fraction(3, 10_000)
EXIT_TURNOVER = Fraction(1, 10)
ISSUER_CAP = Fraction(1, 10)

READ_AUDIT = """
import json
import os
from pathlib import Path
import runpy
import sys
import sysconfig

reads = set()
calls = 0
numpy_metadata = (Path(sysconfig.get_path("purelib")) / "numpy-2.3.5.dist-info" / "direct_url.json").resolve()

def observe(event, args):
    if event != "open" or isinstance(args[0], int):
        return
    flags = args[2]
    if flags & os.O_ACCMODE != os.O_RDONLY:
        return
    path = Path(os.fsdecode(args[0]))
    if path.suffix in (".csv", ".json"):
        resolved = path.resolve()
        if resolved != numpy_metadata:
            reads.add(str(resolved))

def observe_optimizer(frame, event, arg):
    global calls
    if (event == "call" and frame.f_code.co_name == "minimize"
            and frame.f_globals.get("__name__", "").startswith("scipy.optimize")):
        calls += 1

script = sys.argv[1]
sys.argv = sys.argv[1:]
sys.addaudithook(observe)
sys.setprofile(observe_optimizer)
try:
    runpy.run_path(script, run_name="__main__")
finally:
    sys.setprofile(None)
    print("AUDIT", json.dumps({"reads": sorted(reads), "search_calls": calls}))
"""

VERIFY_AUDIT = """
import runpy
import sys

def observe(event, args):
    if event == "import" and str(args[0]).split(".")[0] in ("search", "scipy", "numpy"):
        raise RuntimeError("Численный поиск в повторной проверке")

script = sys.argv[1]
sys.argv = sys.argv[1:]
sys.addaudithook(observe)
runpy.run_path(script, run_name="__main__")
"""


def write_rows(path, fields, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(fields)
        writer.writerows(rows)


def write_json(path, document):
    path.write_text(json.dumps(document, sort_keys=True) + "\n", encoding="utf-8")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def artificial_input(folder, signal, positive):
    folder.mkdir()
    day = signal.isoformat()
    shares = dict.fromkeys(NAMES, 0)
    shares.update({HOLDING: 50, EXIT: 100})
    write_rows(folder / "state.csv",
               ("model", "signal", "nav_usd", "settled_usd", "unsettled_usd", "rights_usd"),
               [("M", day, 100000, 85000, 0, 0)])
    write_rows(folder / "holdings.csv",
               ("model", "signal", "security_id", "held_shares", "mark_usd"),
               [("M", day, security, quantity, 100) for security, quantity in shares.items()])
    write_rows(folder / "marks.csv", ("signal", "security_id", "active", "signal_at_utc", "mark_usd"),
               [(day, security, int(security != EXIT), f"{day}T23:00:00Z", 100) for security in shares])

    history = [[-0.09, -0.05, -0.01] for _ in NAMES]
    history[0] = [0.04, 0.08, 0.12] if positive else history[0]
    history[1] = [-0.04, 0.0, 0.04]
    # Разность строк каждой пары направлена по одной из 16 координат
    ranks = [[0.5] * len(NAMES) for _ in range(60)]
    for index in range(len(NAMES)):
        ranks[2 * index][index] = 0.25
        ranks[2 * index + 1][index] = 0.75
    start = signal - timedelta(days=100)
    intervals = [[(start + timedelta(days=index + offset)).isoformat() for offset in range(3)]
                 for index in range(60)]
    write_json(folder / "forecast.json", {
        "signal": day,
        "ids": list(NAMES),
        "weight": "1/60",
        "training_dates": [(start - timedelta(days=1)).isoformat()],
        "last_train_exit": start.isoformat(),
        "forecasts": {"history": history},
        "ranks": ranks,
        "intervals": intervals,
    })


def launch(script, source, result, audit=None):
    path = str(MODULE / script)
    entry = ["-c", audit, path] if audit else [path]
    return subprocess.run(
        [sys.executable, "-I", "-B", *entry, str(source), str(result)],
        cwd=source.parent,
        capture_output=True,
        encoding="utf-8",
        check=False,
    )


class SyntheticMarkowitzTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        cls.early_input = cls.root / "early-input"
        cls.late_input = cls.root / "late-input"
        cls.early_out = cls.root / "early-out"
        cls.late_out = cls.root / "late-out"
        artificial_input(cls.early_input, EARLY, positive=True)
        artificial_input(cls.late_input, LATE, positive=False)
        for source, output in ((cls.early_input, cls.early_out), (cls.late_input, cls.late_out)):
            result = launch("run.py", source, output)
            if result.returncode:
                context = output / "certificates.json"
                report = read_json(context).get("issues") if context.is_file() else None
                raise AssertionError((result.returncode, result.stdout, result.stderr, report))

    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=self.root)
        self.addCleanup(temp.cleanup)
        self.scratch = Path(temp.name)

    def targets(self, folder, signal):
        with (folder / "targets.csv").open(newline="", encoding="utf-8") as stream:
            reader = csv.reader(stream, strict=True)
            self.assertEqual(tuple(next(reader)), EXPECTED_HEADER)
            rows = list(reader)
        result = {}
        for model, day, security, status, quantity in rows:
            self.assertEqual((model, day), ("M", signal.isoformat()))
            self.assertNotIn(security, result)
            result[security] = (status, int(quantity))
        return result

    def audit(self, result):
        record, = (line for line in result.stdout.splitlines() if line.startswith("AUDIT "))
        return json.loads(record.removeprefix("AUDIT "))

    def test_active_constraints_change_on_artificial_inputs(self):
        expected = {security: ("CELL", 0) for security in (*NAMES, EXIT)}
        expected[HOLDING] = ("HOLD", 50)
        self.assertEqual(self.targets(self.late_out, LATE), expected)
        expected[CHANGING] = ("CELL", 99)
        self.assertEqual(self.targets(self.early_out, EARLY), expected)

        for output, label in ((self.early_out, "top_buy"), (self.late_out, "zero")):
            certificate = read_json(output / "certificates.json")
            self.assertEqual(certificate["status"], "PASS")
            self.assertEqual(certificate["search_calls"], 4)
            self.assertEqual(set(certificate["cases"]), set(CASES))
            for name, case in certificate["cases"].items():
                exit_weight = Fraction(float(EXIT_TURNOVER)) if name.endswith("/binary64") else EXIT_TURNOVER
                cap = ISSUER_CAP * (1 - FEE * exit_weight) / (1 + ISSUER_CAP * FEE)
                active_weight = cap if label == "top_buy" else Fraction(0)
                self.assertEqual(case["labels"][CHANGING], label)
                self.assertEqual(case["labels"][HOLDING], "hold")
                self.assertFalse(case["risky_active"])
                proof = case["proof"]
                self.assertEqual(proof["status"], "CERTIFIED")
                self.assertEqual(Fraction(proof["positions"][CHANGING]["weight"]), active_weight)
                self.assertEqual(Fraction(proof["positions"][EXIT]["weight"]), 0)
                self.assertEqual(Fraction(proof["exit_turnover"]), exit_weight)
                self.assertEqual(Fraction(proof["capital"]), 1 - FEE * (active_weight + exit_weight))

    def assert_rejection(self, result, status, probe):
        diagnostic = result.stderr.strip()
        self.assertNotEqual(result.returncode, 0, (probe, result.stdout))
        self.assertTrue(diagnostic.startswith(status), (probe, result.stdout, diagnostic))
        self.assertIn(EARLY.isoformat(), diagnostic)
        self.assertIn("M", diagnostic)
        print(f"{probe} {diagnostic}")

    def test_rebuilds_matching_proofs_without_numerical_search(self):
        for source, output in ((self.early_input, self.early_out), (self.late_input, self.late_out)):
            result = launch("verify.py", source, output, VERIFY_AUDIT)
            self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))

    def test_rejects_replaced_matrix_in_admissible_forecast(self):
        source = self.scratch / "source"
        shutil.copytree(self.early_input, source)
        forecast = source / "forecast.json"
        document = read_json(forecast)
        document["ranks"][0][0] = 0.2
        write_json(forecast, document)
        result = launch("verify.py", source, self.early_out, VERIFY_AUDIT)
        self.assert_rejection(result, "STOP", "matrix")

    def reject_modified_certificate(self, change, status, probe):
        output = self.scratch / "output"
        shutil.copytree(self.early_out, output)
        file = output / "certificates.json"
        document = read_json(file)
        change(document["cases"])
        write_json(file, document)
        result = launch("verify.py", self.early_input, output, VERIFY_AUDIT)
        self.assert_rejection(result, status, probe)

    def test_rejects_false_active_label(self):
        def change(cases):
            cases[CASES[0]]["labels"][CHANGING] = "zero"

        self.reject_modified_certificate(change, "STOP", "label")

    def test_rejects_negative_multiplier(self):
        def change(cases):
            cases[CASES[0]]["proof"]["risk_multiplier"] = "-1/1000"

        self.reject_modified_certificate(change, "STOP", "multiplier")

    def test_reports_unknown_for_missing_case_evidence(self):
        def change(cases):
            del cases[CASES[-1]]

        self.reject_modified_certificate(change, "UNKNOWN", "missing_case")

    def test_unavailable_output_stops_before_reading_or_searching(self):
        existing = self.scratch / "existing"
        existing.mkdir()
        sentinel = existing / "keep.txt"
        sentinel.write_bytes(b"already present\n")
        missing_parent = self.scratch / "missing-parent"
        for label, out in (("existing_output", existing), ("missing_parent", missing_parent / "out")):
            with self.subTest(label=label):
                result = launch("run.py", self.early_input, out, READ_AUDIT)
                self.assertNotEqual(result.returncode, 0, (result.stdout, result.stderr))
                self.assertTrue(result.stderr.startswith("STOP"), result.stderr)
                self.assertEqual(self.audit(result), {"reads": [], "search_calls": 0})
                print(f"{label} STOP data_reads=0 search_calls=0")
        self.assertEqual(list(existing.iterdir()), [sentinel])
        self.assertEqual(sentinel.read_bytes(), b"already present\n")
        self.assertFalse(missing_parent.exists())

    def test_one_signal_reads_only_its_four_inputs(self):
        first = self.scratch / "first"
        next_day = self.scratch / "next-day"
        shutil.copytree(self.early_input, first)
        shutil.copytree(self.late_input, next_day)
        (next_day / "forecast.json").write_text("ошибка другого сигнала\n", encoding="utf-8")
        (self.scratch / "archive_fills.csv").write_text("подмена недоступного файла\n", encoding="utf-8")
        for tag in ("poisoned", "isolated"):
            if tag == "isolated":
                shutil.rmtree(next_day)
            out = self.scratch / tag
            result = launch("run.py", first, out, READ_AUDIT)
            self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
            evidence = self.audit(result)
            self.assertEqual(set(evidence["reads"]), {str((first / name).resolve()) for name in INPUT_FILES})
            self.assertEqual(evidence["search_calls"], 4)
            for name in OUTPUT_FILES:
                self.assertEqual((out / name).read_bytes(), (self.early_out / name).read_bytes(), name)


if __name__ == "__main__":
    unittest.main()
