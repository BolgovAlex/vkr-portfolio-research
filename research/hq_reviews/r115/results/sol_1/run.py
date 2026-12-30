"""Повтор расчета R115 Sol 1 по опубликованному реестру условий."""

import argparse
import csv
import hashlib
import json
import sys
from fractions import Fraction
from pathlib import Path


BASE = "research/hq_reviews/r115"
REVISION = "26d2e8be7272e1c9227458281e79719c875ef794"
MANIFEST_SHA256 = "1bcf052e767f665048555a80fb43d67f789753b9a3fae5b38d6aa1aa50e865c0"
TERMS = "shared/terms.csv"
TABLES = ("branches.csv", "events.csv", "neighbors.csv")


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
    return hashes[f"{BASE}/{TERMS}"]


def calculation(root):
    from study import analyze, read_terms

    terms_hash = verify_inputs(root)
    tables, data = analyze(read_terms(root / BASE / TERMS))
    return tables, dict(data, terms_sha256=terms_hash)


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
        writer.writerows({
            k: ",".join(v) if isinstance(v, tuple) else _disk(v) for k, v in row.items()
        } for row in rows)


def write_result(root, output):
    from report import section

    metadata = dict(
        input_revision=REVISION, role="sol_1", manifest_sha256=MANIFEST_SHA256,
        scope=dict(
            market_run="STOP", holder_eligibility="UNKNOWN", settlement="UNKNOWN",
            historical_vintage_availability="UNKNOWN",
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
        markdown = f"# Целое и дробное право на преемника\n\n**{flag}** - {reason}\n"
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
