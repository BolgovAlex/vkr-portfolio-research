"""Статическая сверка трех опубликованных счетов TEST."""

import argparse
import csv
import hashlib
import json
import sys
from fractions import Fraction
from pathlib import Path


BASE = "research/hq_reviews/r113"
REVISION = "3459660cb51494863ab2e47e34324144c61f16c9"
MANIFEST_SHA256 = "e6380b61b6900644c5a9f22bd7d4c7e0d81cb0ea6084bd0858e8ff48b61397e2"
INPUTS = ("shared/ledger.csv.gz", "shared/orders.csv.gz", "shared/status.json")
TABLES = (
    "blocks.csv", "tails.csv", "tail_pairs.csv", "limits.csv", "steps.csv",
    "h_m_steps.csv", "first_divergence_orders.csv",
)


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
    return {name: hashes[f"{BASE}/{name}"] for name in INPUTS}


def calculation(root):
    from inputs import load
    from study import analyze

    hashes = verify_inputs(root)
    tables, summary = analyze(*load(root / BASE / "shared"))
    return tables, dict(summary, input_sha256=hashes)


def write_table(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def encode(value):
    if isinstance(value, Fraction):
        return str(value)
    raise TypeError("Ожидалась точная дробь")


def write_result(root, output):
    from report import section

    metadata = dict(
        input_revision=REVISION, role="sol_1", manifest_sha256=MANIFEST_SHA256,
        scope=dict(data="TEST", market_run="STOP", realised_market_growth="UNKNOWN", annual_risk_m04="UNKNOWN"),
    )
    output.mkdir(parents=True, exist_ok=True)
    try:
        tables, data = calculation(root)
    except ValueError as error:
        flag, _, reason = str(error).partition(": ")
        if flag not in ("UNKNOWN", "STOP"):
            raise
        summary = dict(metadata, status=flag, reason=reason)
        markdown = f"# Сравнение блоков трех счетов TEST\n\n**{flag}** - {reason}\n"
        for name in TABLES:
            (output / name).unlink(missing_ok=True)
    else:
        summary = dict(metadata, status="OK", **data)
        markdown = section(summary)
        for name, rows in zip(TABLES, tables, strict=True):
            write_table(output / name, rows)
    (output / "summary.json").write_text(
        json.dumps(summary, default=encode, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8",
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
