"""Оборот и концентрация на фиксированных пакетах при разных издержках R55"""

import argparse
import csv
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from research.hq_reviews.r55.results.sol_1.chart import build_chart
from research.hq_reviews.r55.results.sol_1.inputs import BASE, LAST, SCOPE, SIGNALS, load
from research.hq_reviews.r55.results.sol_1.limits import concentration_rows
from research.hq_reviews.r55.results.sol_1.turnover import build_packages, continuous_rows, turnover_rows


def calculate(root):
    dates, days, trades, positions = load(root)
    packages = build_packages(days, trades)
    turnover, breakdown = turnover_rows(packages, trades)
    bounds, proof = continuous_rows(packages)
    tables = concentration_rows(dates, days, trades, positions, packages)
    tables.update({
        "turnover.csv": turnover, "second_package.csv": breakdown,
        "turnover_bounds.csv": bounds, "turnover_proof.csv": proof,
    })
    return tables, build_chart(packages, bounds)


def write_outputs(destination, tables, receipt, image=None):
    destination.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        with (destination / name).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    if image is not None:
        (destination / "turnover_r55.svg").write_bytes(image)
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
        scope=SCOPE, base_revision=BASE, first_day=SIGNALS[0], last_day=LAST,
        third_package_scope="PREPARATION_ONLY", submission="STOP", S09_M2="STOP", real_transition_2020_03_02="STOP",
        real_execution="UNKNOWN", actual_credit="UNKNOWN", spendable_cash="UNKNOWN", order_book="UNKNOWN",
        annual_result="NOT_RUN",
    )
    try:
        tables, image = calculate(root)
    except ValueError as error:
        message = str(error)
        source = "UNKNOWN" if ("UNKNOWN" in message or "отсутствует" in message) else "STOP"
        write_outputs(args.destination, {}, dict(**receipt, status="STOP", source_status=source, reason=message))
        return 1
    write_outputs(args.destination, tables, dict(**receipt, status="OK",
                                                output_rows={name: len(rows) for name, rows in tables.items()}), image)
    return 0


if __name__ == "__main__":
    sys.exit(main())
