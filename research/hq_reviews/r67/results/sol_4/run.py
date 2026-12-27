"""Повтор раздельных расчетов цен R25 и искусственных совместных событий"""

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

BASE = "55c46ddf45a8c58dd33cad91bcb1a2587fcdd8b1"
CYCLE = "research/hq_reviews/r67"
KIT_SHA256 = "396ed10f99e437ba488f134114acd63b813efd9865b78404b0aca0fa102c449a"
R25 = "research/hq_reviews/r25"
R58 = "research/hq_reviews/r58"
R64 = "research/hq_reviews/r64"
STATIC_INPUTS = {
    "windows": f"{R25}/inputs/windows.csv", "sessions": f"{R25}/inputs/sessions.csv",
    "universe": f"{R25}/inputs/universe.csv", "marks": f"{R25}/results/sol_1/output/marks.csv",
    "closes": f"{R25}/results/terra_a/closes.csv", "execution": f"{R25}/results/terra_a/execution.csv",
    "settlements": f"{R25}/results/terra_b/final/settlements.csv",
}


def pinned_inputs(repo):
    sources = []
    data = {}

    def fetch(path, digest):
        try:
            payload = (repo / path).read_bytes()
        except OSError as error:
            raise FileNotFoundError(path) from error
        if sha256(payload).hexdigest() != digest:
            raise ValueError(f"{path}/PINNED_HASH_MISMATCH")
        sources.append({"path": path, "sha256": digest})
        data[path] = payload

    def pins(path):
        return {key: sha for sha, key in (line.split(maxsplit=1) for line in data[path].decode().splitlines())}

    root_kit = f"{CYCLE}/kit.sha256"
    fetch(root_kit, KIT_SHA256)
    current = pins(root_kit)
    all_pins = current.copy()
    for number in range(66, 58, -1):
        path = f"research/hq_reviews/r{number}/kit.sha256"
        fetch(path, current[path])
        current = pins(path)
        all_pins = current | all_pins
    for path in (f"{CYCLE}/control_case.py", f"{R64}/practice.py", f"{R64}/results/sol_4/adapter.py",
                 *(f"{R58}/results/{role}/adapter.py" for role in ("sol_2", "sol_3", "sol_4"))):
        fetch(path, all_pins[path])
    manifest = f"{R58}/inputs/manifest.csv"
    fetch(manifest, current[manifest])
    archive_pins = {row["path"]: row["sha256"] for row in csv.DictReader(data[manifest].decode().splitlines())}
    for path in STATIC_INPUTS.values():
        fetch(path, archive_pins[path])
    return sources, {key: list(csv.DictReader(data[path].decode().splitlines())) for key, path in STATIC_INPUTS.items()}


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")


def write_csv(path, rows):
    if rows:
        fields = list(dict.fromkeys(field for row in rows for field in row))
        with path.open("w", newline="", encoding="utf-8") as target:
            writer = csv.DictWriter(target, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)


def run(repo, out):
    out.mkdir(parents=True, exist_ok=True)
    operational = {
        "base_sha": BASE, "strict_transition_2020_03_02": "STOP", "new_market_run": "NOT_GRANTED",
        "real_execution": "UNKNOWN", "observed_order_book": "UNKNOWN", "real_e_c_performance": "UNKNOWN",
    }
    try:
        sources, data = pinned_inputs(repo)
    except (FileNotFoundError, KeyError, ValueError) as error:
        status = "UNKNOWN" if isinstance(error, FileNotFoundError) else "STOP"
        write_json(out / "status.json", {**operational, "status": status, "issues": [{"key": "pins", "reason": str(error)}]})
        return 2

    from price_coverage import price_coverage
    from exits import exit_analysis
    from report import chapter, exit_figure
    from synthetic import run_examples

    coverage = price_coverage(**data)
    exits = exit_analysis(*(data[key] for key in ("windows", "universe", "marks", "closes", "execution", "settlements")))
    issues = [*coverage["issues"], *exits["issues"]]
    status = "STOP" if "STOP" in (coverage["status"], exits["status"]) else (
        "UNKNOWN" if "UNKNOWN" in (coverage["status"], exits["status"]) else "OK"
    )
    try:
        exercise = run_examples()
    except ValueError as error:
        exercise = None
        status = "STOP"
        issues.append({"key": "control_case", "reason": str(error)})
    write_json(out / "status.json", {
        **operational, "status": status, "issues": issues, "coverage": coverage["summary"], "exits": exits["summary"],
        "synthetic": exercise["summary"] if exercise else {"status": "STOP"},
    })
    tables = {**coverage["rows"], **exits["rows"], "input_versions.csv": sources}
    if exercise is not None:
        tables.update(exercise["rows"])
        write_json(out / "example.json", exercise["example"])
        write_json(out / "synthetic_cases.json", exercise["fixtures"])
    for name, rows in tables.items():
        write_csv(out / name, rows)
    if status != "OK" or exercise is None:
        return 2
    (out / "section.md").write_text(chapter(coverage, exits, exercise), encoding="utf-8")
    (out / "figure.svg").write_text(exit_figure(exits), encoding="utf-8")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    return run(args.repo, args.out)


if __name__ == "__main__":
    raise SystemExit(main())
