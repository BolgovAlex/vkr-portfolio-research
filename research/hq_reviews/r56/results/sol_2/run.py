from argparse import ArgumentParser
import csv
from fractions import Fraction
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from figure import render
from risk import risk_tables
from valuation import (
    SCOPE, affine_paths, compare_growth, exit_values, funding_tables, gates_for_books,
    read_daily, read_tape, read_terminal, require,
)


BASE = "ef92c6c694ea962311bb32f1edb5d877db5add13"
INPUT_DIR = "research/hq_reviews/r56/inputs"
NAMES = ("daily.csv", "trades.csv", "terminal.csv", "claims.csv")
INPUTS = tuple(f"{INPUT_DIR}/{name}" for name in NAMES)


def load_pinned(root):
    pins = {}
    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        digest, path = line.split()
        require(path not in pins, f"Дубликат хеша {path}")
        pins[path] = digest
    require(pins.keys() == set(INPUTS), "Изменилась опись входов Сол 2")
    tables = {}
    for path in INPUTS:
        data = (root / path).read_bytes()
        require(sha256(data).hexdigest() == pins[path], f"Хеш входа не совпал {path}")
        rows = list(csv.DictReader(StringIO(data.decode("utf-8"), newline="")))
        require(all(None not in row and None not in row.values() for row in rows), f"Неполная строка {path}")
        tables[Path(path).name] = rows
    return tables


def calculate(inputs):
    paths, dates = read_daily(inputs["daily.csv"])
    limits, cost_u = read_tape(inputs["trades.csv"])
    stocks = read_terminal(inputs["terminal.csv"], inputs["claims.csv"], paths)
    levels = affine_paths(paths, dates, cost_u)
    gates, caps = gates_for_books(paths, limits)
    funding, intervals = funding_tables(gates, caps)
    exits, wrong = exit_values(paths, stocks)
    growth = compare_growth(paths, exits)
    return {
        "exit.csv": exits, "growth.csv": growth, "accounting_example.csv": wrong,
        "funding.csv": funding, "funding_intervals.csv": intervals,
        **risk_tables(paths, dates, levels, stocks, exits, caps),
    }


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: str(value) if isinstance(value, Fraction) else value
                             for key, value in row.items()})


def write_status(out, **result):
    status = {
        "source_revision": BASE, "scope": SCOPE,
        "strict_transition_2020_03_02": "STOP", "S09-M2": "STOP", "submission": "STOP",
        "annual_slots": {"status": "NOT_GRANTED", "count": 72},
        "annual_risk": "UNKNOWN", "market_execution": "UNKNOWN", "exit_executability": "UNKNOWN",
        "market_depth": "UNKNOWN", "actual_credit": "UNKNOWN", "cash_available": "UNKNOWN",
        **result,
    }
    (out / "status.json").write_text(json.dumps(status, ensure_ascii=False, indent=2) + "\n",
                                     encoding="utf-8", newline="\n")
    manifest = "".join(
        f"{sha256(path.read_bytes()).hexdigest()}  {path.name}\n" for path in sorted(out.iterdir())
    )
    (out / "output.sha256").write_text(manifest, encoding="utf-8", newline="\n")


def run(root, out):
    out.mkdir(parents=True, exist_ok=False)
    try:
        tables = calculate(load_pinned(root))
        diagram = render(tables["growth.csv"], tables["risk_curves.csv"])
    except (OSError, KeyError, ValueError, ArithmeticError, csv.Error) as error:
        write_status(out, calculation="UNKNOWN", dependent="STOP", reason=str(error))
        return 2
    for filename, rows in tables.items():
        write_csv(out / filename, rows)
    (out / "exit_growth_and_risk.svg").write_text(diagram, encoding="utf-8", newline="\n")
    write_status(out, calculation="PASS", valuation="EXIT_ESTIMATE", end_date="2020-02-28",
                 levels_per_book=41, pinned_rates=6, fixed_fills_before_exit=64)
    return 0


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("repo", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    raise SystemExit(run(args.repo.resolve(), args.out.resolve()))
