"""R57 Сол 3. Мост прав, условных выплат и оценок стоимости."""

import argparse
import csv
import hashlib
import io
import json
import sys
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE_SHA = "2338ce3ca50ca328f7c1d4752f4cd1a4fbb9d1f1"
INPUTS = "research/hq_reviews/r57/inputs"
INPUT_FILES = {"kit", "daily", "trades", "positions", "rights"}


def read_inputs(root):
    from ledger import require

    bodies = {}
    for record in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        expected, rel = record.split()
        path = Path(rel)
        require(path.suffix == ".csv" and path.parent.as_posix() == INPUTS
                and path.stem in INPUT_FILES and path.stem not in bodies, f"лишний вход {rel}")
        try:
            body = (root / path).read_bytes()
        except OSError as exc:
            raise ValueError(f"недоступен вход {rel}") from exc
        require(hashlib.sha256(body).hexdigest() == expected, f"хеш входа {rel}")
        bodies[path.stem] = body
    require(bodies.keys() == INPUT_FILES, "неполный набор из пяти файлов")
    return {name: list(csv.DictReader(io.StringIO(bodies[name].decode("utf-8-sig"), newline="")))
            for name in ("daily", "positions", "rights")}


def analyse(tables):
    from comparison import comparison_tables
    from ledger import income_tables, load_events, load_levels, open_by_date
    from omissions import omission_tables

    dates, levels = load_levels(tables["daily"])
    events = load_events(tables["rights"], tables["positions"], dates)
    active = open_by_date(events, dates, levels)
    income, contribution = income_tables(events, levels, active)
    daily, accounts, months, crossings, peaks = comparison_tables(dates, levels, active)
    omission_daily, witnesses = omission_tables(dates, levels, active)
    return {
        "income": income, "income_by_event": contribution, "daily_accounts": accounts, "daily_pairs": daily,
        "monthly_pairs": months, "zero_crossings": crossings, "max_distortion": peaks,
        "omission_daily": omission_daily, "omission_witnesses": witnesses,
    }


def write_csv(path, rows):
    fields = list(dict.fromkeys(key for row in rows for key in row))
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: f"{v:.15f}" if isinstance(v, Decimal) else v for k, v in row.items()})


def write_status(path, **fields):
    from ledger import END, SCOPE

    data = dict(
        base_sha=BASE_SHA, scope=SCOPE, end=END, actual_credit="UNKNOWN", actual_spendability="UNKNOWN",
        actual_settlement="UNKNOWN", submission="STOP", real_transition="STOP", annual_run="STOP", **fields,
    )
    path.write_text(json.dumps(data, sort_keys=True, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(HERE))
    from ledger import require
    from manuscript import write_manuscript

    args.output.mkdir(parents=True, exist_ok=True)
    require(not any(args.output.iterdir()), "выходной каталог должен быть пустым")
    status_path = args.output / "status.json"
    try:
        results = analyse(read_inputs(args.root))
    except (ValueError, KeyError, OSError) as exc:
        write_status(status_path, calculation="STOP", result="UNKNOWN", reason=str(exc))
        raise SystemExit(f"STOP: зависимый вывод UNKNOWN ({exc})") from exc
    for name, rows in results.items():
        write_csv(args.output / f"{name}.csv", rows)
    write_manuscript(args.output, results)
    write_status(status_path, calculation="FIXED", rights_coverage="36_RECORDS_12_KEYS")


if __name__ == "__main__":
    main()
