"""Дневные остатки всех девяти книг R70 и сверка после переноса"""

import argparse
import csv
import json
import sys
from collections import defaultdict
from hashlib import sha256
from pathlib import Path


BASE = Path("research/hq_reviews/r122")
REVISION = "452dc2f89e6f83aee1b94ae9b983a656895ef1be"
MANIFEST_SHA = "a044b99460bd06e4f8c9559de69016aa9ac4274046c9dbc10da52d5ca6fc904b"
HEADERS = {
    "calendar": "year,model,date",
    "fills": "year,model,date,ordinal,issue,qty,price,fee",
    "actions": "issue,date,split,unit_status,rate,due,cash_status,corrected",
    "signals": "year,model,signal",
    "positions": "year,model,signal,issue,position",
    "controls": "year,model,date,marked_positions_usd,nav_usd,position_count",
}
TABLES = {
    "daily": "year,model,date,prior_known,prior_unknown,closing_known,closing_unknown,position_count,"
             "control_position_count,count_status,recorded_fills",
    "lots": "year,model,date,issue,prior,closing,recorded_fill_qty,blocker",
    "signals": "year,model,date,observed_positions,matched,mismatched,unknown,status",
    "signal_lots": "year,model,date,issue,observed,closing,status,prior,recorded_fill_qty,split,blocker",
    "traces": "year,model,date,issue,prior,closing,recorded_fill_qty,earlier_signal,stale_position,difference,signal_snapshot",
    "blockers": "year,model,date,issue,prior,recorded_fill_qty,split,unit_status,reason",
    "unit_checks": "issue,date,split,unit_status,positive_prior_books,unknown_prior_books",
}


def verify_inputs(root):
    manifest = (root / BASE / "sol_1.sha256").read_bytes()
    if sha256(manifest).hexdigest() != MANIFEST_SHA:
        raise ValueError("STOP: опись Sol 1 расходится с закрепленным входом")
    hashes = {}
    for line in manifest.decode("utf-8").splitlines():
        expected, relative = line.split(maxsplit=1)
        if sha256((root / relative).read_bytes()).hexdigest() != expected:
            raise ValueError(f"STOP: контрольная сумма не совпадает для {relative}")
        hashes[relative] = expected
    return hashes


def _read(shared, name):
    with (shared / (name + ".csv")).open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != HEADERS[name].split(","):
            raise ValueError(f"STOP: заголовок {name} расходится с контрактом")
        for row in reader:
            if None in row or None in row.values():
                raise ValueError(f"STOP: нарушена форма строки {name} {reader.line_num}")
            yield row


def _insert(index, key, value, source):
    if key in index:
        raise ValueError(f"STOP: повтор ключа {source} {key}")
    index[key] = value


def load_tape(shared):
    from api import MODELS, YEARS

    books = {(year, model): [] for year in YEARS for model in MODELS}
    for row in _read(shared, "calendar"):
        key = row["year"], row["model"]
        if key not in books:
            raise ValueError(f"STOP: неизвестная книга calendar {key}")
        books[key].append(row)
    if sum(map(len, books.values())) != 2280:
        raise ValueError("STOP: расходится число дат девяти книг")
    for (year, model), rows in books.items():
        if not rows or min(row["date"] for row in rows) != f"{int(year) - 1}-12-31":
            raise ValueError(f"STOP: отсутствует первое закрытие {year}/{model}")
    fills = defaultdict(list)
    for row in _read(shared, "fills"):
        key = row["year"], row["model"]
        if key not in books:
            raise ValueError(f"STOP: неизвестная книга fills {key}")
        fills[key].append(row)
    if sum(map(len, fills.values())) != 1387:
        raise ValueError("STOP: расходится число сохраненных исполнений")
    days = {row["date"] for rows in books.values() for row in rows}
    actions = defaultdict(dict)
    for row in _read(shared, "actions"):
        if row["date"] not in days:
            raise ValueError(f"STOP: дата actions вне переданного календаря {row['date']}")
        _insert(actions[row["date"]], row["issue"], row, "actions")
    return books, fills, actions


def _controls(shared, history):
    from api import integer

    expected = {(row["year"], row["model"], row["date"]) for rows in history.values() for row in rows}
    signals, controls = {}, {}
    for row in _read(shared, "signals"):
        key = row["year"], row["model"], row["signal"]
        if key not in expected:
            raise ValueError(f"STOP: сигнал вне календаря {key}")
        _insert(signals, key, {}, "signals")
    if len(signals) != 108:
        raise ValueError("STOP: расходится число наблюдаемых сигналов")
    for row in _read(shared, "positions"):
        key = row["year"], row["model"], row["signal"]
        qty = integer(row["position"], "positions.position")
        if key not in signals or qty <= 0 or not row["issue"].strip():
            raise ValueError(f"STOP: некорректная сигнальная позиция {key}/{row['issue']}")
        _insert(signals[key], row["issue"], qty, f"positions {key}")
    for row in _read(shared, "controls"):
        key = row["year"], row["model"], row["date"]
        count = integer(row["position_count"], "controls.position_count")
        if key not in expected or count < 0:
            raise ValueError(f"STOP: некорректный контроль числа позиций {key}")
        _insert(controls, key, count, "controls")
    if set(controls) != expected:
        raise ValueError("STOP: отсутствует контроль для части дат")
    return signals, controls


def calculate(root):
    from api import integer, inventory
    from study import analyze

    hashes = verify_inputs(root)
    shared = root / BASE / "shared"
    calendar, fills, actions = load_tape(shared)
    history = {}
    fills_by_key = defaultdict(dict)
    for key, days in calendar.items():
        book_actions = [row for day in days for row in actions.get(day["date"], {}).values()]
        book_fills = fills.get(key, [])
        history[key] = inventory(days, book_fills, book_actions)
        for row in book_fills:
            fills_by_key[(*key, row["date"])][row["issue"]] = integer(row["qty"], "fills.qty")
    # Сохраненный состав читается только после построения всех девяти книг
    signals, controls = _controls(shared, history)
    tables, data = analyze(history, fills_by_key, actions, signals, controls)
    if data["first_signal_mismatch"] or data["first_count_mismatch"]:
        status = "STOP"
    elif data["blocked_issues"]:
        status = "UNKNOWN"
    else:
        status = "OK"
    receipt = dict(
        status=status, role="sol_1", revision=REVISION, manifest_sha256=MANIFEST_SHA, input_sha256=hashes, **data,
        limits={
            "new_market_run": "STOP", "real_broker_positions": "UNKNOWN",
            "units_assumption": "Датированные количества R70 и единицы R116 считаются совместимыми",
            "unrecorded_movements": "UNKNOWN", "inter_signal_lots": "Условное восстановление от пустого счета",
        },
    )
    return tables, receipt


def _encode(value):
    if value is None:
        return "UNKNOWN"
    if isinstance(value, dict):
        return {key: _encode(entry) for key, entry in value.items()}
    if isinstance(value, list):
        return [_encode(entry) for entry in value]
    return value


def write_result(root, output):
    from report import section

    tables, receipt = calculate(root)
    output.mkdir(parents=True, exist_ok=True)
    for (name, header), rows in zip(TABLES.items(), tables, strict=True):
        with (output / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=header.split(","), lineterminator="\n")
            writer.writeheader()
            writer.writerows(map(_encode, rows))
    (output / "summary.json").write_text(
        json.dumps(_encode(receipt), ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (output / "section.md").write_text(section(tables, receipt), encoding="utf-8")
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        write_result(args.root, args.output)
    finally:
        sys.path.pop(0)


if __name__ == "__main__":
    main()
