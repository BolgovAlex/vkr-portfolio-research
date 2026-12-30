"""Центрированные ранги по известным значениям одного месячного среза S03"""

from datetime import date
from decimal import Decimal
from fractions import Fraction
from importlib.util import module_from_spec, spec_from_file_location
from math import isfinite
from pathlib import Path


# Схема принадлежит общей ленте R124, при импорте данные не читаются
_spec = spec_from_file_location("r124_tape", Path(__file__).resolve().parents[2] / "tape.py")
if _spec is None or _spec.loader is None:
    raise ImportError("R124 tape")
tape = module_from_spec(_spec)
_spec.loader.exec_module(tape)
FIELDS = tape.FIELDS
_FIELD_SET = frozenset(FIELDS)


def _number(value):
    if isinstance(value, Decimal):
        return value.is_finite()
    if isinstance(value, float):
        return isfinite(value)
    return isinstance(value, (int, Fraction)) and not isinstance(value, bool)


def _values(rows):
    if not isinstance(rows, (list, tuple)):
        raise ValueError("rows: нужен один месячный срез")
    day = None
    data = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("rows: нужна строка словаря")
        if day is None:
            current = row.get("day")
            if not isinstance(current, str):
                raise ValueError("day: нужна строка даты")
            try:
                day = date.fromisoformat(current).isoformat()
            except ValueError as exc:
                raise ValueError("day: нужна дата ISO") from exc
        if row.get("day") != day:
            raise ValueError("day: разные даты или неверная запись даты")
        ticker = row.get("ticker")
        if not isinstance(ticker, str) or not ticker.strip():
            raise ValueError("ticker: нет архивной метки")
        if ticker in data:
            raise ValueError(f"ticker: повтор {day} {ticker}")
        if type(row.get("observed")) is not bool:
            raise ValueError(f"observed: нужен bool у {ticker}")
        values = row.get("values")
        if not isinstance(values, dict) or values.keys() != _FIELD_SET:
            raise ValueError(f"values: нарушена схема полей у {ticker}")
        for field, value in values.items():
            if value is not None and not _number(value):
                raise ValueError(f"values: {ticker} {field} не является конечным числом")
        data[ticker] = values
    return data


def ranks(rows):
    """По всем архивным меткам и полям вернуть точную дробь либо None"""
    data = _values(rows)
    result = {ticker: dict.fromkeys(FIELDS) for ticker in sorted(data)}
    for field in FIELDS:
        ordered = sorted((v[field], ticker) for ticker, v in data.items() if v[field] is not None)
        n = len(ordered)
        i = 0
        while i < n:
            j = i + 1
            while j < n and ordered[j][0] == ordered[i][0]:
                j += 1
            # В группе мест от i+1 до j ровно i значений ниже и n-j выше
            centered = Fraction(i - (n - j), 2 * n)
            for k in range(i, j):
                result[ordered[k][1]][field] = centered
            i = j
    return result
