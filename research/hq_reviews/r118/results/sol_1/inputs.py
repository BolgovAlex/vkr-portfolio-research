"""Загрузка месячных численностей и проверка вложенности групп"""

import csv
from collections import defaultdict
from datetime import date


WIDE = (
    "month", "signal", "end", "sessions", "p_features", "p_label", "p_left",
    "full", "full_incomplete", "full_no_positive", "p60", "p60_incomplete",
    "p60_no_positive", "p60_incomplete_positive", "last_only", "last_no_ret", "prior_break",
)
REASONS = ("month", "price", "membership", "cause", "n")
AXES = {
    "cause": ("last_only", "last_no_ret", "prior_break"),
    "price": ("quote", "zero", "blank", "absent"),
    "membership": ("in", "out", "unknown", "absent"),
}
MONTHS = tuple(f"{year}-{month:02}" for year in range(1972, 2022) for month in range(1, 13))


def _read(folder, filename, header, size):
    with (folder / filename).open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        if tuple(reader.fieldnames or ()) != header:
            raise ValueError(f"STOP: заголовок {filename} расходится с контрактом")
        rows = list(reader)
    if len(rows) != size or any(None in row or None in row.values() for row in rows):
        raise ValueError(f"STOP: недопустимое число или форма строк {filename}")
    return rows


def _count(value, field, month):
    if value == "":
        return None
    try:
        number = int(value)
    except ValueError as error:
        raise ValueError(f"STOP: в {month} поле {field} должно быть целым") from error
    if number < 0:
        raise ValueError(f"STOP: в {month} поле {field} отрицательное")
    return number


def difference(total, part):
    return None if total is None or part is None else total - part


def _ordered(row, *fields):
    counts = [row[name] for name in fields if row[name] is not None]
    if counts != sorted(counts):
        raise ValueError(f"STOP: в {row['month']} нарушена вложенность {'/'.join(fields)}")


def _partition(row, name, *components):
    counts = [row[name], *(row[key] for key in components)]
    if None not in counts and counts[0] != sum(counts[1:]):
        raise ValueError(f"STOP: в {row['month']} расходятся части {name}")


def _validate_wide(wide):
    if tuple(row["month"] for row in wide) != MONTHS:
        raise ValueError("STOP: месячный календарь расходится с описью")
    previous_end = None
    for row in wide:
        month = row["month"]
        signal, end = (date.fromisoformat(row[key]) for key in ("signal", "end"))
        if (row["signal"] != signal.isoformat() or row["end"] != end.isoformat()
                or end.isoformat()[:7] != month or signal.isoformat()[:7] >= month
                or (previous_end is not None and signal != previous_end)):
            raise ValueError(f"STOP: в {month} расходятся границы сессий")
        for field in WIDE[3:]:
            row[field] = _count(row[field], field, month)
        if not row["sessions"]:
            raise ValueError(f"STOP: в {month} отсутствуют сессии")
        row["strict_p60"] = difference(row["p60"], row["p60_incomplete"])
        row["p9_incomplete"] = difference(row["p_features"], row["p_label"])
        _ordered(row, "p_left", "p_label", "p_features", "full")
        _ordered(row, "p60_no_positive", "p60_incomplete", "p60", "p_features", "full")
        _ordered(row, "full_no_positive", "full_incomplete", "full")
        _ordered(row, "p60_no_positive", "full_no_positive")
        _ordered(row, "p60_incomplete", "p9_incomplete", "full_incomplete")
        _ordered(row, "strict_p60", "p_label")
        _partition(row, "p60_incomplete", "p60_no_positive", "p60_incomplete_positive")
        _partition(row, "p60_no_positive", *AXES["cause"])
        previous_end = end


def _group_reasons(raw, wide):
    grouped = defaultdict(dict)
    for row in raw:
        month = row["month"]
        cell = tuple(row[axis] for axis in AXES)
        count = _count(row["n"], "n", month)
        if (month not in MONTHS or not count
                or any(row[axis] not in allowed for axis, allowed in AXES.items())
                or (row["price"] == "absent") != (row["membership"] == "absent")):
            raise ValueError(f"STOP: некорректная ячейка причин в {month}")
        if cell in grouped[month]:
            raise ValueError(f"STOP: повтор ячейки причин в {month}")
        grouped[month][cell] = count
    for row in wide:
        month = row["month"]
        cells = grouped.get(month, {})
        total = row["p60_no_positive"]
        if total is None:
            continue
        if sum(cells.values()) != total:
            raise ValueError(f"STOP: причины в {month} не покрывают число концов без положительной цены")
        for cause in AXES["cause"]:
            if row[cause] is not None and row[cause] != sum(n for cell, n in cells.items() if cell[0] == cause):
                raise ValueError(f"STOP: контроль {cause} в {month} не совпадает с reasons")
    return grouped


def load(folder, scope):
    tables = scope["tables"]
    wide = _read(folder, "wide.csv", WIDE, tables["wide.csv"])
    reasons = _read(folder, "reasons.csv", REASONS, tables["reasons.csv"])
    _validate_wide(wide)
    window = [row for row in wide if row["month"] >= "1997-01"]
    for field, expected in scope["wide_1997_2021"].items():
        counts = [row[field] for row in window]
        if None in counts or sum(counts) != expected:
            raise ValueError(f"STOP: контрольная численность {field} за 1997-2021 расходится")
    return wide, _group_reasons(reasons, wide)
