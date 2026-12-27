"""Выпуск расчетов и готового раздела главы R57"""

import argparse
import csv
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from research.hq_reviews.r57.results.sol_1.chapter import render
from research.hq_reviews.r57.results.sol_1.inputs import BASE, FIRST, LAST, SCOPE, load
from research.hq_reviews.r57.results.sol_1.study import calculate


def write_outputs(destination, tables, receipt, chapter=None):
    destination.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        with (destination / name).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    if chapter is not None:
        section, defense, chart = chapter
        (destination / "section.md").write_text(section, encoding="utf-8")
        (destination / "defense.md").write_text(defense, encoding="utf-8")
        (destination / "figure.svg").write_bytes(chart)
    (destination / "receipt.json").write_text(
        json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    if root != ROOT:
        parser.error("Укажи корень репозитория с этим run.py")
    receipt = dict(
        scope=SCOPE, base_revision=BASE, first_day=FIRST, last_day=LAST,
        submission="STOP", real_transition_2020_03_02="STOP", S09_M2="STOP", real_execution="UNKNOWN",
        actual_credit="UNKNOWN", spendable_cash="UNKNOWN", order_book="UNKNOWN", annual_result="NOT_RUN",
    )
    try:
        tables, sample = calculate(*load(root))
    except ValueError as error:
        write_outputs(args.destination, {}, dict(**receipt, status="STOP", source_status="UNKNOWN", reason=str(error)))
        return 1
    write_outputs(args.destination, tables, dict(**receipt, status="OK",
                                                output_rows={name: len(rows) for name, rows in tables.items()}),
                  render(tables, sample))
    return 0


if __name__ == "__main__":
    sys.exit(main())
