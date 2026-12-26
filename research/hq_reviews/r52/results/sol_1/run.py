"""Минимальные сведения для доказательства норм концентрации R52"""

import argparse
import csv
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from research.hq_reviews.r52.results.sol_1.inputs import BASE, FIRST, LAST, SCOPE, InputError, load
from research.hq_reviews.r52.results.sol_1.study import DELETION_FIELDS, calculate


def write_outputs(destination, tables, receipt):
    destination.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        with (destination / name).open("w", encoding="utf-8", newline="") as stream:
            fields = DELETION_FIELDS if name == "deletions.csv" else tuple(rows[0])
            writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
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
        scope=SCOPE, base_revision=BASE, first_day=FIRST, last_day=LAST, S09_M2="STOP",
        submission="STOP", real_transition_2020_03_02="STOP", real_quotes_if_missing="UNKNOWN",
        real_event_coverage="UNKNOWN", actual_credit="UNKNOWN", spendable_cash="UNKNOWN", annual_result="NOT_RUN",
    )
    try:
        tables = calculate(*load(root))
    except InputError as error:
        write_outputs(args.destination, {}, dict(**receipt, status="STOP", source_status=error.status,
                                                reason=str(error)))
        return 1
    write_outputs(args.destination, tables, dict(**receipt, status="OK",
                                                output_rows={name: len(rows) for name, rows in tables.items()}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
