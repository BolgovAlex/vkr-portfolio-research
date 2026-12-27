"""Повторить анализ заявок и оборота R70 на закрепленных таблицах"""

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

from books import ARCHIVE, CURRENT, Issue, archived_books, require, r68_books
from chapter import section
from report import tables


BASE = "1358088f23896d74c70a446abfb5559f983ca302"
BASE_ARCHIVE = "126d30812db1de4948be44498aca8fe1b5fd90ee"
R70 = Path("research/hq_reviews/r70")
R68 = Path("research/hq_reviews/r68/shared")
ARCHIVE_FILES = ("books", "daily", "fills", "local", "orders", "packets", "positions", "signals")
R68_COUNTS = {"accounts": 759, "batches": 36, "orders": 431}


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


def csv_rows(root: Path, relative: Path, count: int):
    with (root / relative).open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    require(len(rows) == count, str(relative), "число строк расходится с описью", "UNKNOWN")
    return rows


def calculate(root: Path) -> tuple[dict[str, Any], dict[str, list[dict[str, Any]]]]:
    receipt: dict[str, Any] = dict(
        role="sol_1", base_revision=BASE, scope="US_DEVELOPMENT_THREE_SEPARATE_STARTS",
        archival_s01_status="UNKNOWN", current_annual_2019_and_2021_status="UNKNOWN",
        market_execution_status="UNKNOWN", new_policy_budget="STOP", control_ec_admission="NOT_GRANTED",
    )
    try:
        checked = verify_inputs(root)
        receipt["inputs_sha256"] = checked
        manifest_path = R70 / "archive/manifest.json"
        manifest = json.loads((root / manifest_path).read_text(encoding="utf-8"))
        require(manifest["base"] == BASE_ARCHIVE, str(manifest_path), "ревизия архива отличается")
        data = {}
        for name in ARCHIVE_FILES:
            file = f"{name}.csv"
            relative = R70 / "archive" / file
            metadata = manifest["files"][file]
            require(checked[str(relative)] == metadata["sha256"], str(relative), "хеш в архивной описи отличается")
            data[name] = csv_rows(root, relative, metadata["rows"])
        data["fields"] = csv_rows(root, R70 / "fields.csv", 9)
        current_data = {name: csv_rows(root, R68 / f"{name}.csv", count) for name, count in R68_COUNTS.items()}
        old, lines = archived_books(data)
        current = r68_books(current_data)
        output = tables([*old, *current], lines)
    except Issue as error:
        return dict(receipt, status=error.status, issues=[dict(key=error.key, reason=str(error))]), {}
    receipt.update(
        status="OK", issues=[], archive_schema=manifest["schema"], archive_revision=manifest["base"],
        sources={year: dict(name=items[0], git_blob=items[1], sha256=items[2]) for year, items in manifest["sources"].items()},
        archive_books=len(old), archive_checked_orders=len(lines),
        archive_local_order_differences=sum(r["local_match"] != "MATCH" for r in lines),
        archive_fills=sum(r["execution_status"] == "FILLED" for r in lines),
        archive_no_fill_rows=sum(r["execution_status"] == "NO_FILL_ROW" for r in lines),
        archive_unknown_fill_classes=sum(r["trade_class"] == "unknown" for r in lines),
        archive_batch_count=sum(r["version"] == ARCHIVE for r in output["turnover"]),
        archive_proved_pre_nav_batches=sum(r["version"] == ARCHIVE and r["strict_status"] == "OK" for r in output["turnover"]),
        current_proved_pre_nav_batches=sum(r["version"] == CURRENT and r["strict_status"] == "OK" for r in output["turnover"]),
        archived_mean_with_start_matches=sum(r.get("archived_with_start") == "MATCH" for r in output["annual"]),
        archived_mean_without_start_matches=sum(r.get("archived_without_start") == "MATCH" for r in output["annual"]),
    )
    return receipt, output


def scalar(value):
    return str(value) if isinstance(value, Fraction) else value


def write(destination: Path, receipt, output):
    destination.mkdir(parents=True, exist_ok=False)
    for name, rows in output.items():
        columns = list(dict.fromkeys(column for row in rows for column in row))
        with (destination / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
            writer.writeheader()
            writer.writerows({key: scalar(value) for key, value in row.items()} for row in rows)
    (destination / "receipt.json").write_text(
        json.dumps(receipt, default=scalar, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (destination / "section.md").write_text(section(receipt, output), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    receipt, output = calculate(args.root)
    write(args.destination, receipt, output)
    return 0 if receipt["status"] == "OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())
