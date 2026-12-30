"""Повтор расчета R111 Sol 1 на закрепленной описи."""

import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path


BASE = "research/hq_reviews/r111"
REVISION = "e4ef315845dd35e0022ed38513f1b0aadba83970"
MANIFEST_SHA256 = "a5cb8f2e3ff94391c0272e740ae2948de10ea76ecab46d4b4d153cb482847419"
INPUT_FILES = ("frame/calendar.csv", "frame/members.csv", "shared/matrix.csv.gz")


def verify_inputs(root):
    manifest = root / BASE / "sol_1.sha256"
    if not manifest.is_file():
        raise ValueError("UNKNOWN: отсутствует sol_1.sha256")
    raw = manifest.read_bytes()
    if hashlib.sha256(raw).hexdigest() != MANIFEST_SHA256:
        raise ValueError("STOP: изменена закрепленная опись sol_1.sha256")
    verified = {}
    for line in raw.decode("utf-8").splitlines():
        expected, name = line.split(maxsplit=1)
        path = root / name
        if not path.is_file():
            raise ValueError(f"UNKNOWN: отсутствует файл описи {name}")
        with path.open("rb") as stream:
            observed = hashlib.file_digest(stream, "sha256").hexdigest()
        if observed != expected:
            raise ValueError(f"STOP: SHA-256 не совпадает для {name}")
        verified[name] = observed
    return {name: verified[f"{BASE}/{name}"] for name in INPUT_FILES}


def calculation(root):
    from inputs import read_calendar, read_matrices, read_members
    from study import analyze

    hashes = verify_inputs(root)
    base = root / BASE
    calendar = read_calendar(base / INPUT_FILES[0])
    members = read_members(base / INPUT_FILES[1], calendar)
    matrices = read_matrices(base / INPUT_FILES[2], members)
    modes, windows, summary = analyze(calendar, members, matrices)
    for name in (
        "worst_update", "worst_covariance_move", "worst_matrix_element_move", "biggest_dimension_composition",
    ):
        row = summary[name]
        if row is not None:
            summary[name] = dict(row, signal=calendar[row["t"]]["signal"], next_signal=calendar[row["next_t"]]["signal"])
    return modes, windows, dict(summary, input_sha256=hashes)


def write_table(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_result(root, output):
    from report import section

    metadata = dict(
        input_revision=REVISION, manifest_sha256=MANIFEST_SHA256, role="sol_1",
        scope=dict(
            market_run="STOP", verified_market_years=0, holder_returns="UNKNOWN",
            historical_vintage_availability="UNKNOWN",
        ),
    )
    output.mkdir(parents=True, exist_ok=True)
    try:
        modes, windows, data = calculation(root)
    except ValueError as error:
        flag, _, reason = str(error).partition(": ")
        if flag not in ("UNKNOWN", "STOP"):
            raise
        summary = dict(metadata, status=flag, reason=reason)
        markdown = f"# Моменты и эффективная размерность\n\n**{flag}** - {reason}\n"
        for name in ("moments.csv", "transitions.csv"):
            (output / name).unlink(missing_ok=True)
    else:
        summary = dict(metadata, status="OK", **data)
        markdown = section(summary)
        write_table(output / "moments.csv", modes)
        write_table(output / "transitions.csv", windows)
    (output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8",
    )
    (output / "section.md").write_text(markdown, encoding="utf-8")
    return summary["status"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        return 0 if write_result(args.root, args.output) == "OK" else 1
    finally:
        sys.path.pop(0)


if __name__ == "__main__":
    raise SystemExit(main())
