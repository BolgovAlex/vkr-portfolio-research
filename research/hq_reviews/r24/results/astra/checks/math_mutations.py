"""Проверки независимого математического аудита на копиях итоговых таблиц"""
import csv
from fractions import Fraction as F
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def mutate(path, change):
    with path.open(encoding="utf-8", newline="") as stream:
        data = list(csv.DictReader(stream))
    row = data[0]
    if change == "coherent_interval_shift":
        for name in ("common_lo_bp", "common_hi_bp", "independent_lo_bp", "independent_hi_bp", "archive_bp"):
            row[name] = str(F(row[name])+F(1,10**18))
    elif change == "duplicate":
        data[-1] = row
    elif change == "missing":
        data.pop()
    else:
        row[change] = "0" if row[change] != "0" else "1"
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(row))
        writer.writeheader()
        writer.writerows(data)


def test(auditor, source, result):
    checks = []
    for case in ("original", "coherent_interval_shift", "duplicate", "missing", "narrowing_bp",
                 "common_touch", "independent_strict", "common_opposite", "independent_contains_zero",
                 "first_loss", "first_opposite"):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            for name in ("bounds.csv", "thresholds.csv"):
                (folder/name).write_bytes((result/name).read_bytes())
            if case != "original":
                mutate(folder/("thresholds.csv" if case.startswith("first_") else "bounds.csv"), case)
            cmd = [sys.executable, "-I", "-B", auditor, source, folder]
            proc = subprocess.run(cmd, capture_output=True, text=True)
            data = json.loads(proc.stdout)
            target = (0,"PASS") if case == "original" else (2,"STOP")
            if (proc.returncode, data["status"]) != target:
                raise RuntimeError((case, proc.stdout, proc.stderr))
            checks.append(dict(case=case, code=proc.returncode, **data))
    return checks


if __name__ == "__main__":
    print(json.dumps(test(*map(Path,sys.argv[1:])), sort_keys=True, indent=2))
