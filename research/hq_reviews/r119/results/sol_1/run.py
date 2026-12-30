"""Повтор Sol 1 на гистограмме R119"""

import argparse
import csv
import json
import sys
from fractions import Fraction
from hashlib import sha256
from pathlib import Path


BASE = Path("research/hq_reviews/r119")
REVISION = "45590d3fb4777c0f23d5be214fbb85172a18133d"
MANIFEST_SHA = "ae606c466cf993709d64272e5ac9ecee651fe2c7f267e252ae3fc70392134c65"
TABLES = ("marginals.csv", "intersections.csv", "joint.csv", "witness.csv")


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


def read_incidence(path):
    from study import COLUMNS

    seen = set()
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        if tuple(reader.fieldnames or ()) != COLUMNS:
            raise ValueError("STOP: заголовок incidence.csv расходится с контрактом")
        for raw in reader:
            try:
                if None in raw or None in raw.values():
                    raise ValueError
                row = {k: raw[k] if k == "scenario" else int(raw[k]) for k in COLUMNS}
            except ValueError as error:
                raise ValueError(f"STOP: недопустимая строка incidence.csv {reader.line_num}") from error
            tr, uses, cur, common, same, n = (row[k] for k in COLUMNS[2:])
            if (not 0 <= tr <= uses <= 60 * tr or not 0 <= common <= cur
                    or not 0 <= same <= min(tr, cur) or tr + cur == 0 or n <= 0):
                raise ValueError(f"STOP: несовместимые численности incidence.csv {reader.line_num}")
            key = tuple(row[k] for k in COLUMNS[:-1])
            if key in seen:
                raise ValueError(f"STOP: повтор класса incidence.csv {reader.line_num}")
            seen.add(key)
            yield row


def calculate(root):
    from study import analyze

    hashes = verify_inputs(root)
    shared = root / BASE / "shared"
    scope = json.loads((shared / "scope.json").read_text(encoding="utf-8"))
    incidence = shared / "incidence.csv"
    if (scope["packages"], scope["first"], scope["last"], scope["public"]["incidence.csv"]) != (
        600, "1972-01", "2021-12", hashes[str(BASE / "shared" / "incidence.csv")],
    ):
        raise ValueError("STOP: расхождение календаря или описи проекции")
    tables, data = analyze(read_incidence(incidence))
    return tables, dict(
        status="OK" if all(row["status"] == "OK" for row in data["joint"]) else "UNKNOWN",
        role="sol_1", revision=REVISION, manifest_sha256=MANIFEST_SHA, input_sha256=hashes, **data,
        limits={
            "calendar_end": scope["last"], "market_run": "STOP", "number_of_provider_requests": "UNKNOWN",
            "actual_portfolio": scope["actual_portfolio"], "actual_resolution_per_history": "UNKNOWN",
            "historical_availability": "UNKNOWN",
        },
    )


def _encode(value):
    if isinstance(value, Fraction):
        return str(value)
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
    manuscript = section(receipt)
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
