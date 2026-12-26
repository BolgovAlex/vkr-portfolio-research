#!/usr/bin/env python3
"""Сборка календаря Terra B по закрепленным входам"""

import csv
import hashlib
import sys
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCHEDULE_FIELDS = (
    "model", "security_id", "origin", "planned_date", "session", "claim_usd",
    "actual_credit", "actual_available",
)
CALENDAR_FIELDS = (
    "security_id", "origin", "planned_date", "previous_session", "next_session",
    "future_rights", "future_amount_usd",
)
VERSION_FIELDS = ("path", "sha256")


def load_schedule():
    """Исполняет исходник модуля без использования кеша байткода"""
    path = HERE / "schedule.py"
    module = types.ModuleType("r39_terra_b_schedule")
    module.__file__ = str(path)
    sys.modules[module.__name__] = module
    exec(compile(path.read_bytes(), str(path), "exec"), module.__dict__)
    return module


def validated_rows(rows, fields):
    if not isinstance(rows, list):
        raise ValueError("таблица должна быть списком")
    for row in rows:
        if not isinstance(row, dict) or set(row) != set(fields):
            raise ValueError("неверные поля таблицы")
        if any(not isinstance(row[name], str) for name in fields):
            raise ValueError("все значения таблицы должны быть строками")
    return rows


def write_csv(path, fields, rows):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def build(root, output):
    module = load_schedule()
    result = module.compute(root)
    schedule = validated_rows(result["schedule"], SCHEDULE_FIELDS)
    calendar = validated_rows(result["calendar"], CALENDAR_FIELDS)
    versions = sorted(validated_rows(result["input_versions"], VERSION_FIELDS),
                      key=lambda row: row["path"])
    if len(schedule) != 3 or len(calendar) != 3 or len(versions) != 9:
        raise ValueError("неполное покрытие результата или входов")
    output.mkdir(parents=True, exist_ok=False)
    write_csv(output / "schedule.csv", SCHEDULE_FIELDS, schedule)
    write_csv(output / "calendar.csv", CALENDAR_FIELDS, calendar)
    write_csv(output / "input_versions.csv", VERSION_FIELDS, versions)
    names = ("calendar.csv", "input_versions.csv", "schedule.csv")
    hashes = [f"{hashlib.sha256((output / name).read_bytes()).hexdigest()}  {name}\n"
              for name in names]
    (output / "output.sha256").write_text("".join(hashes), encoding="utf-8")


def main(argv):
    if len(argv) != 3:
        raise SystemExit("использование: run.py ROOT OUTPUT")
    try:
        build(Path(argv[1]).resolve(), Path(argv[2]).resolve())
    except Exception as exc:
        if hasattr(exc, "status") and hasattr(exc, "reason"):
            raise SystemExit(f"{exc.status}: {exc.reason}") from exc
        raise


if __name__ == "__main__":
    main(sys.argv)
