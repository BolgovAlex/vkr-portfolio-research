"""Локальный повтор Sol 1 на выданных проекциях R117"""

import argparse
import csv
import json
import sys
from fractions import Fraction
from hashlib import sha256
from pathlib import Path


REVISION = "e85363a606d573c6b65d4d3251a2648af7edb4e8"
BASE = Path("research/hq_reviews/r117")
MANIFEST_SHA = "230cf08d1c838ad3dbd7004d092f1a6f9d918914c37787908c2918777c31f070"
TABLES = ("limits.csv", "coverage.csv", "signal_checks.csv", "exceptions.csv", "needs.csv", "nearest.csv")


def verify_inputs(root):
    manifest = (root / BASE / "sol_1.sha256").read_bytes()
    if sha256(manifest).hexdigest() != MANIFEST_SHA:
        raise ValueError("STOP: опись Sol 1 расходится с закрепленной ревизией")
    hashes = {}
    for line in manifest.decode("utf-8").splitlines():
        expected, relative = line.split(maxsplit=1)
        if sha256((root / relative).read_bytes()).hexdigest() != expected:
            raise ValueError(f"STOP: контрольная сумма не совпадает для {relative}")
        hashes[relative] = expected
    return hashes


def calculate(root):
    from inputs import load
    from study import analyze

    hashes = verify_inputs(root)
    shared = root / BASE / "shared"
    scope = json.loads((shared / "scope.json").read_text(encoding="utf-8"))
    tables, data = analyze(*load(shared, scope), scope)
    receipt = dict(
        status="OK",
        role="sol_1",
        revision=REVISION,
        manifest_sha256=MANIFEST_SHA,
        input_sha256=hashes,
        **data,
        limitations={
            "scope": "Сохраненные условные книги США R68 и R70, раздельно, до 2021-12-31 включительно",
            "execution_basis": "Локальное совпадение номинальной единицы книги и S04 на дату сравнения",
            "market_run": "STOP",
            "historical_availability": "UNKNOWN",
            "r70_no_fill_reason": "UNKNOWN",
            "market_execution": "UNKNOWN",
            "wide_market_25y": "UNKNOWN",
        },
    )
    return tables, receipt


def _encoded(value):
    if value is None:
        return "UNKNOWN"
    if isinstance(value, Fraction):
        return str(value)
    if isinstance(value, (tuple, list)):
        return [_encoded(item) for item in value]
    if isinstance(value, dict):
        return {key: _encoded(item) for key, item in value.items()}
    return value


def _csv_value(value):
    if isinstance(value, tuple):
        return "|".join(str(_encoded(item)) for item in value)
    return _encoded(value)


def write_result(root, output):
    from report import section

    tables, receipt = calculate(root)
    manuscript = section(tables, receipt)
    output.mkdir(parents=True, exist_ok=True)
    for name, rows in zip(TABLES, tables, strict=True):
        if rows:
            with (output / name).open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
                writer.writeheader()
                writer.writerows({key: _csv_value(value) for key, value in row.items()} for row in rows)
    (output / "summary.json").write_text(
        json.dumps(_encoded(receipt), ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (output / "section.md").write_text(manuscript, encoding="utf-8")
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        write_result(args.root, args.output)
    finally:
        sys.path.pop(0)


if __name__ == "__main__":
    main()
