"""Офлайн-повтор документированных условий и расчета по восьми остаткам"""

import argparse
import csv
import json
import sys
from fractions import Fraction
from hashlib import sha256
from pathlib import Path


BASE = Path("research/hq_reviews/r123")
REVISION = "75148d3f15b80cf04ebf7375c13c5d35356c67da"
MANIFEST_SHA = "4b0f648a0900f01a1fbf93a5368483cc6ec845ea2ff9e5e5a2661708eac2f125"
CASE_HEADER = ("issue", "date", "symbol", "anchor", "signal", "pay_hint", "assignment", "rate", "due")
POSITION_HEADER = ("year", "model", "date", "issue", "prior")


def verify_inputs(root):
    manifest = (root / BASE / "sol_1.sha256").read_bytes()
    if sha256(manifest).hexdigest() != MANIFEST_SHA:
        raise ValueError("STOP: опись Sol 1 расходится с закрепленным входом")
    hashes = {}
    for line in manifest.decode("utf-8").splitlines():
        expected, relative = line.split(maxsplit=1)
        if sha256((root / relative).read_bytes()).hexdigest() != expected:
            raise ValueError(f"STOP: контрольная сумма не совпадает для {relative}")
        hashes[relative] = expected
    return hashes


def _read(path, header, size):
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        if tuple(reader.fieldnames or ()) != header:
            raise ValueError(f"STOP: заголовок {path.name} расходится с контрактом")
        rows = list(reader)
    if len(rows) != size or any(None in row or None in row.values() for row in rows):
        raise ValueError(f"STOP: расходится форма или число строк {path.name}")
    return rows


def _sign(number):
    if number is None:
        return "UNKNOWN"
    if number == 0:
        return "ZERO"
    return "POSITIVE" if number > 0 else "NEGATIVE"


def _price_effect(rights, example):
    previous, close = (Fraction(example[k]) for k in ("previous_close", "close"))
    split = example["later_split_factor"]
    result = []
    for row in rights:
        if (row["issue"], row["date"]) != (example["issue"], example["date"]):
            continue
        prior = row["prior"]
        repricing = (close - previous) * prior
        accrued = row["accrued"]
        rate = row["rate"]
        total = repricing + accrued if accrued is not None else None
        scaled_rate = rate / split if rate is not None else None
        result.append(dict(
            year=row["year"], model=row["model"], issue=row["issue"], date=row["date"], prior=prior,
            previous_close=previous, close=close, price_change_usd=repricing, nominal_right_usd=accrued,
            change_with_right_usd=total, price_change_sign=_sign(repricing), change_with_right_sign=_sign(total),
            later_split_factor=split, rate_per_post_split_share=scaled_rate,
            change_if_mixed_units_usd=repricing + prior * scaled_rate if scaled_rate is not None else None,
        ))
    return result


def calculate(root):
    from api import apply_rights, build_findings

    hashes = verify_inputs(root)
    cases = _read(root / BASE / "shared" / "sol_1.csv", CASE_HEADER, 3)
    positions = _read(root / BASE / "shared" / "sol_1_positions.csv", POSITION_HEADER, 8)
    evidence_file = Path(__file__).with_name("evidence.json")
    recorded = evidence_file.read_bytes()
    evidence = json.loads(recorded)
    sources = evidence["sources"]
    findings, links = build_findings(cases, evidence["facts"], sources)
    rights = apply_rights(cases, positions, findings)
    price = _price_effect(rights, evidence["price_example"])
    result = dict(
        status="OK" if all(r["accrued"] is not None and r["due"] is not None for r in rights) else "UNKNOWN",
        role="sol_1", revision=REVISION, manifest_sha256=MANIFEST_SHA, input_sha256=hashes,
        evidence_sha256=sha256(recorded).hexdigest(), cases=len(findings), positions=len(rights),
        matched_cases=sum(r["match"] in ("EX", "PAY") for r in findings),
        known_amounts=sum(r["accrued"] is not None for r in rights),
        ex_unknown=sum(r["ex"] == "UNKNOWN" for r in findings), price_effect=price,
        limits={
            "actual_credit": "UNKNOWN", "historical_availability": "UNKNOWN",
            "historical_exchange_ex": "UNKNOWN", "new_market_run": "STOP",
            "application_scope": "RETROSPECTIVE",
        },
    )
    return (findings, sources, links, rights, price), result


def _encode(value):
    if value is None:
        return "UNKNOWN"
    if isinstance(value, Fraction):
        return str(value)
    if isinstance(value, dict):
        return {key: _encode(part) for key, part in value.items()}
    if isinstance(value, list):
        return [_encode(part) for part in value]
    return value


def write_result(root, output):
    from api import FINDING_FIELDS, SOURCE_FIELDS
    from report import section

    tables, result = calculate(root)
    output.mkdir(parents=True, exist_ok=True)
    names = ("findings", "sources", "linkage", "effects", "nee_price_effect")
    for index, (name, rows) in enumerate(zip(names, tables, strict=True)):
        header = (FINDING_FIELDS, SOURCE_FIELDS)[index] if index < 2 else tuple(rows[0])
        with (output / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=header, lineterminator="\n")
            writer.writeheader()
            writer.writerows(map(_encode, rows))
    (output / "summary.json").write_text(
        json.dumps(_encode(result), ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (output / "section.md").write_text(section(tables, result), encoding="utf-8")
    return result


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
