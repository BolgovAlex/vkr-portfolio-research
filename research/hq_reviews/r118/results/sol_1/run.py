"""Повтор Sol 1 на переданных проекциях R118"""

import argparse
import csv
import json
import sys
from hashlib import sha256
from pathlib import Path


BASE = Path("research/hq_reviews/r118")
REVISION = "d8077784ba7c6fcd84a0175c562d8498d0bb674c"
MANIFEST_SHA = "6387b5d0cba76fe1113288525beb141c9ea4a73259189bdce87b35da17cefb35"
TABLES = ("monthly.csv", "horizons.csv", "reason_cells.csv", "reason_margins.csv")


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
    tables, data = analyze(*load(shared, scope))
    receipt = dict(
        status="OK", role="sol_1", revision=REVISION, manifest_sha256=MANIFEST_SHA, input_sha256=hashes, **data,
        limits={
            "market_run": "STOP",
            "calendar_end": "2021-12-31",
            "actual_selection_and_ranks": "UNKNOWN",
            "overlap_across_months": "UNKNOWN",
            "overlap_between_strategies": "UNKNOWN",
            "historical_availability": "UNKNOWN",
            "strict_label_recovery_in_practice": "UNKNOWN",
        },
    )
    return tables, receipt


def _encode(value):
    if value is None:
        return "UNKNOWN"
    if isinstance(value, list):
        return [_encode(item) for item in value]
    if isinstance(value, dict):
        return {key: _encode(item) for key, item in value.items()}
    return value


def write_result(root, output):
    from report import section

    tables, receipt = calculate(root)
    manuscript = section(tables, receipt)
    output.mkdir(parents=True, exist_ok=True)
    for name, rows in zip(TABLES, tables, strict=True):
        with (output / name).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(map(_encode, rows))
    (output / "summary.json").write_text(
        json.dumps(_encode(receipt), ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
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
