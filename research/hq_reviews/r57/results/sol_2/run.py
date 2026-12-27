from argparse import ArgumentParser
import csv
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from attribution import compare_accounts
from chapter import render_defense, render_section
from figure import render
from ledger import (
    SCOPE, account_rows, bridge_days, check_positions, read_levels, read_rights, read_tape, require,
)


BASE = "2338ce3ca50ca328f7c1d4752f4cd1a4fbb9d1f1"
INPUT_DIR = "research/hq_reviews/r57/inputs"
NAMES = ("daily.csv", "trades.csv", "positions.csv", "rights.csv")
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
        try:
            data = (root / path).read_bytes()
        except OSError as error:
            raise ValueError(f"Недоступен закрепленный вход {path}") from error
        require(sha256(data).hexdigest() == pins[path], f"Хеш входа не совпал {path}")
        rows = list(csv.DictReader(StringIO(data.decode("utf-8"), newline="")))
        require(all(None not in row and None not in row.values() for row in rows), f"Неполная строка {path}")
        tables[Path(path).name] = rows
    return tables


def calculate(inputs):
    paths, dates = read_levels(inputs["daily.csv"])
    executions, execution_price = read_tape(inputs["trades.csv"])
    check_positions(inputs["positions.csv"], execution_price, paths)
    grants, paid = read_rights(inputs["rights.csv"], dates)
    daily, totals = bridge_days(paths, dates, executions, grants, paid)
    accounts = account_rows(paths, totals)
    return {"accounts.csv": accounts, "transitions.csv": daily, **compare_accounts(accounts)}


def csv_value(value):
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, Fraction):
        return str(value)
    return value


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: csv_value(value) for key, value in row.items()})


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
        artifacts = {
            "section.md": render_section(tables),
            "defense.md": render_defense(tables),
            "figure.svg": render(tables),
        }
    except (OSError, KeyError, ValueError, ArithmeticError, csv.Error) as error:
        write_status(out, calculation="UNKNOWN", dependent="STOP", reason=str(error))
        return 2
    for filename, rows in tables.items():
        write_csv(out / filename, rows)
    for filename, content in artifacts.items():
        (out / filename).write_text(content, encoding="utf-8", newline="\n")
    write_status(out, calculation="PASS", fixed_fills=64, levels_per_book=41, fee_rates=[3, 10],
                 end_date="2020-02-28", section_words=len(artifacts["section.md"].split()))
    return 0


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("repo", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    raise SystemExit(run(args.repo.resolve(), args.out.resolve()))
