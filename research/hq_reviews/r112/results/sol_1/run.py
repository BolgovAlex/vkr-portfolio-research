"""Повтор расчета R112 Sol 1 на входах из закрепленной описи."""

import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path


BASE = "research/hq_reviews/r112"
REVISION = "a0c04a8bc9978f63d00a3e11e673275a54c4836a"
MANIFEST_SHA256 = "ddc16dc857e52551a30f9d20c6f20f12b8956a72a34fdc106b8788c39b7143e5"
INPUTS = ("frame/thresholds.csv.gz", "frame/spread.csv.gz", "shared/outcomes.csv")
TABLES = ("scores.csv", "comparisons.csv", "contributions.csv", "sensitivity.csv")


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
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if actual != expected:
            raise ValueError(f"STOP: SHA-256 не совпадает для {name}")
        verified[name] = actual
    return {path: verified[f"{BASE}/{path}"] for path in INPUTS}


def calculation(root):
    from inputs import read_forecasts, read_members, read_outcomes
    from study import analyze

    hashes = verify_inputs(root)
    base = root / BASE
    members, signals = read_members(base / INPUTS[0])
    forecasts = read_forecasts(base / INPUTS[1], members)
    outcomes, ends = read_outcomes(base / INPUTS[2], members, signals)
    *tables, summary = analyze(members, signals, forecasts, outcomes, ends)
    return tables, dict(summary, input_sha256=hashes)


def write_table(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_result(root, output):
    from report import section

    metadata = dict(
        input_revision=REVISION, role="sol_1", manifest_sha256=MANIFEST_SHA256,
        scope=dict(market_run="STOP", annual_risk="UNKNOWN", portfolio_return="UNKNOWN",
                   realtime_vintage_availability="UNKNOWN"),
    )
    output.mkdir(parents=True, exist_ok=True)
    try:
        tables, data = calculation(root)
    except ValueError as error:
        flag, _, reason = str(error).partition(": ")
        if flag not in ("UNKNOWN", "STOP"):
            raise
        summary = dict(metadata, status=flag, reason=reason)
        markdown = f"# Ошибка прогноза разброса двух выпусков\n\n**{flag}** - {reason}\n"
        for name in TABLES:
            (output / name).unlink(missing_ok=True)
    else:
        summary = dict(metadata, status="OK", full_panel_status="UNKNOWN" if data["unknown_sources"] else "OK", **data)
        markdown = section(summary)
        for name, rows in zip(TABLES, tables, strict=True):
            write_table(output / name, rows)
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
