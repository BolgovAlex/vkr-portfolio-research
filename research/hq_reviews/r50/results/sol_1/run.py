"""Ориентиры и сопоставимость трех книг на закрепленном префиксе R50"""

import argparse
import csv
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from research.hq_reviews.r50.results.sol_1.benchmark import build_benchmarks
from research.hq_reviews.r50.results.sol_1.inputs import BASE, POINTS, SCOPE, InputError, load
from research.hq_reviews.r50.results.sol_1.scale import build_scaling


def calculate(root):
    dates, levels, trades, market = load(root)
    tables = build_benchmarks(dates, levels, trades, market)
    tables["scale.csv"], tables["strict_intervals.csv"] = build_scaling(dates, levels, trades)
    return tables


def write_outputs(destination, tables, receipt):
    destination.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        with (destination / name).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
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
        scope=SCOPE, base_revision=BASE, first_day=POINTS[0], last_day=POINTS[40],
        real_transition_2020_03_02="STOP", real_next_execution="UNKNOWN", S09_M2="STOP",
        annual_result="NOT_RUN", annual_risk="UNKNOWN",
    )
    try:
        tables = calculate(root)
    except InputError as error:
        write_outputs(args.destination, {}, dict(**receipt, status="STOP", source_status=error.status,
                                                reason=str(error)))
        return 1
    counts = dict(levels=123, transitions_per_book=40, fills=64)
    write_outputs(args.destination, tables, dict(**receipt, status="OK", counts=counts,
                                                output_rows={name: len(rows) for name, rows in tables.items()}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
