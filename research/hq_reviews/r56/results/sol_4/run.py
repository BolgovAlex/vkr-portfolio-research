"""Условная стоимость выхода через два уровня на 28.02.2020."""

import argparse
import csv
import json
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from budget import budget_tables
from chart import write_chart
from depth import chart_inputs, depth_tables
from order import order_tables
from source import BASE, DATE, DIGESTS, SCOPE, VALUATION, load_states, load_terminal


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_status(output, **result):
    state = {
        "base_sha": BASE, "date": DATE, "scope": SCOPE, "valuation": VALUATION,
        "input_sha256": DIGESTS, "actual_execution": "UNKNOWN",
        "actual_depth": "UNKNOWN", "actual_proceeds_availability": "UNKNOWN",
        "actual_rights_availability": "UNKNOWN", "new_submission": "STOP",
        "third_decision": "STOP", "new_orders": 0, "new_executions": 0,
        **result,
    }
    (output / "status.json").write_text(
        json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def build(repo, output):
    output.mkdir(parents=True, exist_ok=True)
    try:
        books, marks, symbols = load_terminal(repo)
        states = load_states(repo, books, marks)
        tables = {
            **depth_tables(books, marks, symbols, states),
            **order_tables(books, marks, states),
            **budget_tables(books, marks, states),
        }
    except (OSError, ValueError, KeyError) as error:
        write_status(output, analysis="STOP", dependent_result="UNKNOWN", reason=str(error))
        return 2

    for name, rows in tables.items():
        write_csv(output / name, rows)
    excess, thresholds = chart_inputs(books, marks)
    write_chart(output / "depth_budget.svg", excess, thresholds)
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
