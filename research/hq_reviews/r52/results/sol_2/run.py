from argparse import ArgumentParser
import csv
from datetime import date
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from measurement import (
    BOOKS, MODES, SCOPE, STATES, Form, Record, bounds_rows, joint_rows, require, single_rows,
)


BASE = "a21c54b9b36397fc08d1a9ab3f009daeb8c15db3"
INPUT_DIR = "research/hq_reviews/r52/inputs"
INPUTS = tuple(f"{INPUT_DIR}/{name}.csv" for name in ("keys", "forms", "allocations"))
CLOSE = date(2020, 2, 28)
EXECUTION = date(2020, 2, 3)


def load_pinned(root):
    pins = {}
    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        digest, path = line.split()
        require(path not in pins, f"Дубликат хеша {path}")
        pins[path] = digest
    require(pins.keys() == set(INPUTS), "Изменилась опись входов Сол 2")
    tables = []
    for path in INPUTS:
        data = (root / path).read_bytes()
        require(sha256(data).hexdigest() == pins[path], f"Хеш входа не совпал {path}")
        rows = list(csv.DictReader(StringIO(data.decode("utf-8"), newline="")))
        require(all(None not in row and None not in row.values() for row in rows),
                f"Неполная строка {path}")
        tables.append(rows)
    return tables


def read_records(rows):
    records, marks = {}, {}
    for row in rows:
        key, security, symbol = (row[name] for name in ("key", "security_id", "symbol"))
        require(key not in records and row["scope"] == SCOPE and symbol,
                f"Ключ, тикер или граница записи {key}")
        value, low, high = (int(row[name]) for name in ("value", "low", "high"))
        when = date.fromisoformat(row["date"])
        is_price = key.startswith("P:")
        require(value >= 0, f"Отрицательное значение {key}")
        if is_price:
            mark = int(row["anchor"])
            require(key == f"P:{security}" and when == CLOSE and row["unit"] == "cents"
                    and mark > 0 and low == (4 * mark + 4) // 5 and high == (6 * mark) // 5,
                    f"Некорректная цена или коридор {key}")
            marks[key] = mark
        else:
            require(key == f"D:{security}:{when.isoformat()}" and EXECUTION < when <= CLOSE
                    and row["unit"] == "micro" and not row["anchor"] and low == 0 and high == value,
                    f"Некорректное право {key}")
        records[key] = Record(value, low, high, is_price, symbol)
    require(len(records) == 29 and len(marks) == 22, "Ожидаются 22 цены и семь прав")
    for key, record in records.items():
        if not record.price:
            require(records[price_key(key)].symbol == record.symbol, f"Тикер права {key}")
    return dict(sorted(records.items())), marks


def price_key(right_key):
    return "P:" + right_key.split(":")[1]


def account_index(rows):
    result = {}
    for row in rows:
        pair = row["model"], row["variant"]
        require(pair not in result and row["scope"] == SCOPE, f"Дубликат или граница формы {pair}")
        result[pair] = row
    require(result.keys() == {(book, variant) for book in BOOKS for variant in STATES},
            "Ожидаются три варианта для каждой из трех книг")
    return result


def read_forms(rows, allocations, records, marks):
    accounts = account_index(allocations)
    forms = {}
    for pair, row in account_index(rows).items():
        require(tuple(row)[5:] == tuple(records), f"Столбцы коэффициентов {pair}")
        terms = {key: int(row[key]) for key in records}
        for key, value in terms.items():
            require(value >= 0, f"Отрицательное количество {pair} {key}")
            if records[key].price:
                require(value % 10_000 == 0, f"Нецелое количество акций {pair} {key}")
            else:
                require(value * 10_000 == terms[price_key(key)], f"Количество прав {pair} {key}")
        archive = accounts[pair]
        constant, known = int(row["constant_micro"]), int(row["known_micro"])
        equity = sum(terms[key] * mark for key, mark in marks.items())
        require(equity == int(archive["equity_micro"])
                and constant == int(archive["before_micro"]) - int(archive["fee_micro"]) - equity,
                f"Исходная стоимость {pair}")
        require(known == int(archive["end_micro"]) ==
                constant + sum(value * records[key].value for key, value in terms.items()),
                f"Известная стоимость {pair}")
        forms[pair] = Form(constant, terms, known)
    return forms


def band_incompatibilities(records):
    return [key for key, r in records.items() if r.price and not r.low <= r.value <= r.high]


def calculate(records, forms):
    incompatible = band_incompatibilities(records)
    tables = {
        "bounds.csv": [], "difference_bounds.csv": [], "width_curve.csv": [],
        "single_budget.csv": [], "joint_budget.csv": [], "joint_curve.csv": [],
    }
    for mode in MODES:
        compatible = mode == "OPEN" or not incompatible
        bounds, differences = bounds_rows(forms, records, mode, compatible)
        single_curve, single_budget = single_rows(forms, records, mode, compatible)
        joint_budget, joint_curve = joint_rows(forms, records, mode, compatible, single_budget)
        for filename, rows in zip(tables, (bounds, differences, single_curve, single_budget,
                                           joint_budget, joint_curve), strict=True):
            tables[filename].extend(rows)
    return tables, incompatible


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_status(out, **result):
    status = {
        "source_revision": BASE, "scope": SCOPE,
        "strict_transition_2020_03_02": "STOP", "S09-M2": "STOP",
        "annual_slots": {"status": "NOT_GRANTED", "count": 72},
        "annual_risk": "UNKNOWN", "market_execution": "UNKNOWN",
        "new_event_coverage": "UNKNOWN", "actual_credit": "UNKNOWN", "cash_available": "UNKNOWN",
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
        key_rows, form_rows, accounts = load_pinned(root)
        records, marks = read_records(key_rows)
        forms = read_forms(form_rows, accounts, records, marks)
        tables, incompatible = calculate(records, forms)
    except (OSError, KeyError, ValueError, ArithmeticError, csv.Error) as error:
        write_status(out, calculation="STOP", reason=str(error))
        return 2
    for filename, rows in tables.items():
        write_csv(out / filename, rows)
    write_status(out, calculation="PARTIAL" if incompatible else "PASS",
                 OPEN="PASS", BAND20="INCOMPATIBLE" if incompatible else "PASS",
                 incompatible_band_keys=incompatible, prices=len(marks),
                 rights=len(records) - len(marks), forms=len(forms))
    return 0


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("repo", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    raise SystemExit(run(args.repo.resolve(), args.out.resolve()))
