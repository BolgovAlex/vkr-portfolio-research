"""Проверка календаря, ключей столбцов и опубликованных 60 строк."""

import csv
import gzip
from collections import defaultdict
from datetime import date
from math import isfinite


GROUPS = ("FIRST", "LAST")
STATUSES = ("NO_PANEL", "WARMUP", "THIN", "READY")
SLOTS = 16
ROWS = 60
COLUMNS = tuple(f"x{i}" for i in range(SLOTS))


def csv_rows(path, fields, compressed=False):
    opener = gzip.open if compressed else open
    with opener(path, "rt", encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file)
        if not fields <= set(reader.fieldnames or ()):
            raise ValueError(f"UNKNOWN: в {path.name} отсутствуют обязательные поля")
        if len(reader.fieldnames) != len(set(reader.fieldnames)):
            raise ValueError(f"STOP: повтор имени поля в {path.name}")
        for row in reader:
            if None in row:
                raise ValueError(f"STOP: лишние значения в строке {reader.line_num} файла {path.name}")
            yield row


def integer(row, field):
    value = row[field]
    if value in ("", None):
        raise ValueError(f"UNKNOWN: отсутствует {field}")
    try:
        return int(value)
    except ValueError as error:
        raise ValueError(f"STOP: неверное целое значение {field}") from error


def read_calendar(path):
    fields = {"t", "month", "return_month", "signal", "status", "overlap"}
    result = {}
    for raw in csv_rows(path, fields):
        t = integer(raw, "t")
        if t in result or not 300 <= t <= 599 or raw["status"] not in STATUSES:
            raise ValueError(f"STOP: некорректный сигнал t={t}")
        month_offset = t - 300
        year, month = divmod(month_offset + 11, 12)
        next_year, next_month = divmod(month_offset, 12)
        if raw["month"] != f"{1996 + year}-{1 + month:02d}":
            raise ValueError(f"STOP: несовместимый месяц сигнала t={t}")
        if raw["return_month"] != f"{1997 + next_year}-{1 + next_month:02d}":
            raise ValueError(f"STOP: несовместимый месяц управления t={t}")
        if not raw["signal"] and raw["status"] != "NO_PANEL":
            raise ValueError(f"UNKNOWN: отсутствует календарная дата t={t}")
        signal = None
        if raw["signal"]:
            try:
                signal = date.fromisoformat(raw["signal"]).isoformat()
            except ValueError as error:
                raise ValueError(f"STOP: неверная календарная дата t={t}") from error
            if signal[:7] != raw["month"]:
                raise ValueError(f"STOP: дата сигнала не соответствует месяцу t={t}")
        result[t] = dict(
            signal=signal, return_month=raw["return_month"], status=raw["status"],
            overlap=integer(raw, "overlap") if raw["status"] == "READY" else None,
        )
    if set(result) != set(range(300, 600)):
        raise ValueError("UNKNOWN: календарь не содержит всех 300 сигналов")
    return result


def read_members(path, calendar):
    groups = defaultdict(dict)
    expected = {(t, group) for t, row in calendar.items() if row["status"] == "READY" for group in GROUPS}
    for raw in csv_rows(path, {"t", "group", "slot", "key"}):
        index = (integer(raw, "t"), raw["group"])
        slot = integer(raw, "slot")
        key = raw["key"]
        if not key:
            raise ValueError(f"UNKNOWN: нет ключа в блоке {index}, столбец {slot}")
        if index not in expected or not 0 <= slot < SLOTS or slot in groups[index]:
            raise ValueError(f"STOP: некорректный или повторный слот {index}, {slot}")
        groups[index][slot] = key
    if groups.keys() != expected:
        raise ValueError("UNKNOWN: в members.csv нет полного списка групп READY")

    members = {}
    for index, slots in groups.items():
        if len(slots) != SLOTS:
            raise ValueError(f"UNKNOWN: не хватает столбцов {index}")
        if len(set(slots.values())) != SLOTS:
            raise ValueError(f"STOP: повтор ключа в группе {index}")
        members[index] = tuple(slots[i] for i in range(SLOTS))
    for t, row in calendar.items():
        if row["status"] == "READY":
            common = set(members[t, "FIRST"]) & set(members[t, "LAST"])
            if len(common) != row["overlap"]:
                raise ValueError(f"STOP: не сходится пересечение составов t={t}")
    return members


def read_matrices(path, members):
    matrices = defaultdict(list)
    for raw in csv_rows(path, {"t", "group", "s", *COLUMNS}, compressed=True):
        t, s = integer(raw, "t"), integer(raw, "s")
        index = (t, raw["group"])
        if index not in members or s != t - 61 + len(matrices[index]) or s > t - 2:
            raise ValueError(f"STOP: несовместимый месяц истории {index}, s={s}")
        if any(raw[col] in ("", None) for col in COLUMNS):
            raise ValueError(f"UNKNOWN: пропущено изменение цены {index}, s={s}")
        try:
            values = [float(raw[col]) for col in COLUMNS]
        except ValueError as error:
            raise ValueError(f"STOP: неверное изменение цены {index}, s={s}") from error
        if any(not isfinite(value) or value < -1 for value in values):
            raise ValueError(f"STOP: недопустимое изменение цены {index}, s={s}")
        matrices[index].append(values)
    if matrices.keys() != members.keys() or any(len(m) != ROWS for m in matrices.values()):
        raise ValueError("UNKNOWN: не все опубликованные окна содержат 60 строк")
    return dict(matrices)
