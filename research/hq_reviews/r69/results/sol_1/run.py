"""Повторить разложение оборота Sol 1 на закрепленных строках R68"""

import argparse
import csv
import hashlib
import json
import sys
from fractions import Fraction
from pathlib import Path
from typing import Any

ROLE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROLE))  # Локальные модули для запуска с -I

from chapter import section
from rotation import FEE_BP, PARTS, InputIssue, audit_rows, calendar_differences, reduction_frontier, require, year_totals


BASE = "126d30812db1de4948be44498aca8fe1b5fd90ee"
SOURCE = "fba6f05fbe67b1d51834559d9e3a492edd50eb5a"
SHARED = Path("research/hq_reviews/r68/shared")
ROW_COUNTS = {"accounts": 759, "batches": 36, "lots": 7862, "orders": 431}
TURNOVER_ALLOWANCE = Fraction(1, 4)


def verify_inputs(root: Path) -> dict[str, str]:
    checked = {}
    for line in (ROLE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        expected, key = line.split(maxsplit=1)
        path = root / key
        require(path.is_file(), key, "закрепленный файл отсутствует", "UNKNOWN")
        observed = hashlib.sha256(path.read_bytes()).hexdigest()
        require(expected == observed, key, "SHA-256 отличается от закрепленной версии")
        checked[key] = observed
    return checked


def load_data(root: Path):
    data = {}
    for name, count in ROW_COUNTS.items():
        path = SHARED / f"{name}.csv"
        with (root / path).open(encoding="utf-8", newline="") as stream:
            data[name] = list(csv.DictReader(stream))
        require(len(data[name]) == count, str(path), "число сохраненных строк отличается от описи", "UNKNOWN")
    return data


def as_rotation_row(row):
    money_fields = ("purchases", "sales", "mandatory_sales", "net", "minimum", *PARTS)
    return {
        **row,
        **{f"{part}_usd": format(Fraction(row[f"{part}_micro"], 1_000_000), ".6f") for part in money_fields},
    }


def calculate(root: Path) -> tuple[dict[str, Any], dict[str, list[dict[str, Any]]]]:
    receipt: dict[str, Any] = dict(
        role="sol_1", base_revision=BASE, source_annual_revision=SOURCE, fee_bp_per_side=FEE_BP,
        scope="US_PLAN_CLOSE_3_DEVELOPMENT", turnover_allowance_pp=100 * TURNOVER_ALLOWANCE,
        strict_market_transition="STOP", control_ec_admission="NOT_GRANTED", market_ec_result="UNKNOWN",
        trading_feasibility_after_reduction="UNKNOWN", policy_result_at_10bp="UNKNOWN",
    )
    try:
        receipt["inputs_sha256"] = verify_inputs(root)
        manifest_path = SHARED / "manifest.json"
        manifest = json.loads((root / manifest_path).read_text(encoding="utf-8"))
        require(manifest["annual"] == SOURCE, str(manifest_path), "годовая ревизия отличается")
        for name in ROW_COUNTS:
            filename = f"{name}.csv"
            require(manifest["files"][filename] == receipt["inputs_sha256"][str(SHARED / filename)],
                    str(manifest_path / filename), "хеш в годовой описи отличается")
        rows, dates = audit_rows(load_data(root))
        annual = year_totals(rows)
        calendar, ranked = calendar_differences(rows, dates)
        target = annual["M"]["gross_ratio"] + TURNOVER_ALLOWANCE
        limits, witnesses = [], []
        for model in ("B", "H"):
            summary, witness = reduction_frontier([row for row in rows if row["model"] == model], target)
            limits.append(dict(model=model, control="M", **summary))
            witnesses.extend(witness)
    except InputIssue as error:
        return dict(receipt, status=error.status, issues=[dict(key=error.key, reason=str(error))]), {}
    receipt.update(
        status="OK", issues=[], verified_rows=ROW_COUNTS, batch_count=len(rows), two_way_nav_checks=len(rows),
        filled_orders=sum(row["filled_orders"] for row in rows), refused_orders=sum(row["refused_orders"] for row in rows),
        unsubmitted_held_positions=sum(row["unsubmitted_held_positions"] for row in rows),
        mandatory_filled_orders=sum(row["mandatory_filled_orders"] for row in rows),
        first_execution=rows[0]["execution"], last_common=next(reversed(dates.values())),
    )
    return receipt, dict(
        rotation=[as_rotation_row(row) for row in rows], annual=list(annual.values()), calendar=calendar,
        largest=ranked, limits=limits, witness=witnesses,
    )


def scalar(value):
    return str(value) if isinstance(value, Fraction) else value


def write_results(destination: Path, receipt, tables) -> None:
    destination.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        if rows:
            with (destination / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
                writer.writeheader()
                writer.writerows({key: scalar(value) for key, value in row.items()} for row in rows)
    (destination / "receipt.json").write_text(
        json.dumps(receipt, default=scalar, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (destination / "section.md").write_text(section(receipt, tables), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    receipt, tables = calculate(args.root)
    write_results(args.destination, receipt, tables)
    return 0 if receipt["status"] == "OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())
