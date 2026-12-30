"""Повтор расчета R116 Sol 1 на опубликованной панели S04."""

import argparse
import csv
import hashlib
import json
import sys
from fractions import Fraction
from pathlib import Path


BASE = "research/hq_reviews/r116"
REVISION = "3da4708a987c42089328151168c909224444af7a"
MANIFEST_SHA256 = "691a2afa8a979de18658d2176ac9f25cdc79b5858c9bd774454b41dc8ccd25d1"
INPUTS = ("paths.csv.gz", "overlay.csv", "events.csv.gz", "scope.json", "counts.json")
TABLES = ("seams.csv", "thresholds.csv", "events.csv")


def verify_inputs(root):
    manifest = root / BASE / "sol_1.sha256"
    if not manifest.is_file():
        raise ValueError("UNKNOWN: отсутствует sol_1.sha256")
    raw = manifest.read_bytes()
    if hashlib.sha256(raw).hexdigest() != MANIFEST_SHA256:
        raise ValueError("STOP: изменена закрепленная опись sol_1.sha256")
    hashes = {}
    for line in raw.decode("utf-8").splitlines():
        expected, name = line.split(maxsplit=1)
        path = root / name
        if not path.is_file():
            raise ValueError(f"UNKNOWN: отсутствует файл описи {name}")
        with path.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if actual != expected:
            raise ValueError(f"STOP: SHA-256 не совпадает для {name}")
        hashes[name] = actual
    return {name: hashes[f"{BASE}/shared/{name}"] for name in INPUTS}


def calculation(root):
    from inputs import path_batches, read_events, read_overlay
    from study import analyze

    hashes = verify_inputs(root)
    shared = root / BASE / "shared"
    scope = json.loads((shared / "scope.json").read_text(encoding="utf-8"))
    counts = json.loads((shared / "counts.json").read_text(encoding="utf-8"))
    tables, data = analyze(
        path_batches(shared / "paths.csv.gz"), read_overlay(shared / "overlay.csv"),
        read_events(shared / "events.csv.gz"), scope, counts,
    )
    return tables, dict(data, input_sha256=hashes)


def _disk(value):
    if value is None:
        return "UNKNOWN"
    if isinstance(value, Fraction):
        return str(value)
    if isinstance(value, dict):
        return {k: _disk(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [_disk(v) for v in value]
    return value


def write_table(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(_disk(row) for row in rows)


def write_result(root, output):
    from report import section

    metadata = dict(
        input_revision=REVISION, role="sol_1", manifest_sha256=MANIFEST_SHA256,
        scope=dict(
            market_run="STOP", historical_vintage_availability="UNKNOWN", execution="UNKNOWN",
            broad_market_link="UNKNOWN", broad_market_years_completed=0,
        ),
    )
    output.mkdir(parents=True, exist_ok=True)
    try:
        tables, data = calculation(root)
    except ValueError as error:
        flag, _, reason = str(error).partition(": ")
        if flag not in ("UNKNOWN", "STOP"):
            raise
        summary = dict(metadata, status=flag, reason=reason)
        markdown = f"# Переход на общем закрытии S04\n\n**{flag}** - {reason}\n"
        for name in TABLES:
            (output / name).unlink(missing_ok=True)
    else:
        summary = dict(metadata, status="OK", **data)
        markdown = section(summary)
        for name, rows in zip(TABLES, tables, strict=True):
            write_table(output / name, rows)
    (output / "summary.json").write_text(json.dumps(_disk(summary), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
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
