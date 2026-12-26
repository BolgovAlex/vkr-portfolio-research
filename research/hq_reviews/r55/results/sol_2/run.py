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
from ledger import SCOPE, check_equity, read_days, read_next_limits, read_packages, require, run_ledger
from risk import assess_risk


BASE = "67b2c1b47552c8530e46032b867a209c2a574e22"
INPUT_DIR = "research/hq_reviews/r55/inputs"
NAMES = ("days.csv", "trades.csv", "positions.csv", "next_buys.csv")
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
    days = read_days(inputs["days.csv"])
    packages = read_packages(inputs["trades.csv"])
    next_limits = read_next_limits(inputs["next_buys.csv"])
    check_equity(inputs["positions.csv"], days)
    tables, base, caps = run_ledger(days, packages, next_limits)
    tables.update(assess_risk(tables["daily.csv"], base, caps))
    return tables, base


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
        "strict_transition_2020_03_02": "STOP", "S09-M2": "STOP",
        "third_reserve": "PREPARATION_ONLY", "submission": "STOP",
        "annual_slots": {"status": "NOT_GRANTED", "count": 72},
        "annual_risk": "UNKNOWN", "market_execution": "UNKNOWN", "market_depth": "UNKNOWN",
        "event_coverage": "UNKNOWN", "actual_credit": "UNKNOWN", "cash_available": "UNKNOWN",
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
        tables, base = calculate(load_pinned(root))
        diagram = render(tables["thresholds.csv"], tables["drawdown_curve.csv"], base)
    except (OSError, KeyError, ValueError, ArithmeticError, csv.Error) as error:
        write_status(out, calculation="STOP", reason=str(error))
        return 2
    for filename, rows in tables.items():
        write_csv(out / filename, rows)
    (out / "fees_and_drawdown.svg").write_text(diagram, encoding="utf-8", newline="\n")
    write_status(out, calculation="PASS", levels_per_book=41, fills=64,
                 first_day="2019-12-31", last_day="2020-02-28", daily_rows=len(tables["daily.csv"]))
    return 0


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("repo", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    raise SystemExit(run(args.repo.resolve(), args.out.resolve()))
