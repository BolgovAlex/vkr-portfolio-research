"""Разложение ценового результата США для главы ВКР"""

import argparse
import csv
import json
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from bounds import benchmark_tables
from chapter import write_materials
from pairs import pair_tables
from source import BASE, DIGESTS, END, SCOPE, START, load_case
from timing import timing_tables


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_status(output, **result):
    status = {
        "base_sha": BASE, "scope": SCOPE, "start": START, "end": END, "mode": "MARK",
        "input_sha256": DIGESTS, "actual_execution": "UNKNOWN",
        "actual_order_book_slippage": "UNKNOWN", "actual_cash_spendability": "UNKNOWN",
        "new_submission": "STOP", "third_decision": "STOP", "new_executions": 0,
        **result,
    }
    (output / "status.json").write_text(
        json.dumps(status, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def build(repo, output):
    output.mkdir(parents=True, exist_ok=True)
    try:
        case = load_case(repo)
        tables = timing_tables(case)
        price_by_model = {row["model"]: row["price_micro"] for row in tables["timing.csv"]}
        tables.update(pair_tables(case.trades, case.statuses))
        tables.update(benchmark_tables(case.trades, price_by_model, case.statuses))
    except (OSError, ValueError, KeyError) as error:
        write_status(output, analysis="STOP", dependent_result="UNKNOWN", reason=str(error))
        return 2

    for name, rows in tables.items():
        write_csv(output / name, rows)
    write_materials(output, tables)
    write_status(output, analysis="PASS")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    return build(args.repo, args.out)


if __name__ == "__main__":
    raise SystemExit(main())
