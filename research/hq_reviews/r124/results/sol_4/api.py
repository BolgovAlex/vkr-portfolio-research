"""Соединение трех поставок признаков S03 на одной сессии."""

from datetime import date
from decimal import Decimal
from fractions import Fraction
from importlib.util import module_from_spec, spec_from_file_location
from math import isfinite
from pathlib import Path

# Импорт по файлу не зависит от имени модуля и настроек пути вызывающей программы
_spec = spec_from_file_location("_r124_tape_contract", Path(__file__).resolve().parents[2] / "tape.py")
if _spec is None or _spec.loader is None:
    raise ImportError("R124: не найден контракт tape.py")
_tape = module_from_spec(_spec)
_spec.loader.exec_module(_tape)

FIELDS = _tape.FIELDS
PRIORITY = _tape.PRIORITY
UNKNOWN = "UNKNOWN"
_FIELDS = frozenset(FIELDS)
_RETURNS = frozenset(FIELDS[:8])
_CANDLES = frozenset(FIELDS[-3:])
_ATR = FIELDS[-1]


def _address(row, origin):
    if not isinstance(row, dict):
        raise ValueError(f"{origin}: требуется словарь строки")
    day, ticker = row.get("day"), row.get("ticker")
    if not isinstance(ticker, str) or not ticker or not isinstance(day, str):
        raise ValueError(f"{origin}: отсутствует ключ day, ticker")
    try:
        normalized = date.fromisoformat(day).isoformat()
    except ValueError as exc:
        raise ValueError(f"{origin}: некорректная ISO-дата {day}") from exc
    if normalized != day:
        raise ValueError(f"{origin}: некорректная ISO-дата {day}")
    return day, ticker


def _number(value):
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, Fraction)):
        return True
    if isinstance(value, Decimal):
        return value.is_finite()
    return isinstance(value, float) and isfinite(value)


def _check_values(row, address, origin):
    values = row.get("values")
    if not isinstance(values, dict) or values.keys() != _FIELDS:
        raise ValueError(f"{origin}: неверный набор values {address}")
    for field, value in values.items():
        if value is not None and not _number(value):
            raise ValueError(f"{origin}: некорректное число {field} {address}")


def _base_rows(base):
    by_ticker = {}
    day = None
    for row in base:
        row_day, ticker = _address(row, "base")
        if day is not None and day != row_day:
            raise ValueError("base: несколько дат в одном срезе")
        day = row_day
        if ticker in by_ticker:
            raise ValueError(f"base: повтор ключа {(day, ticker)}")
        if type(row.get("observed")) is not bool or "sources" in row:
            raise ValueError(f"base: нужна исходная строка с логическим observed {(day, ticker)}")
        _check_values(row, (day, ticker), "base")
        by_ticker[ticker] = row
    return day, by_ticker


def _extra_rows(extra, day, by_ticker):
    supplements = {}
    for row in extra:
        row_day, ticker = _address(row, "extra")
        if row_day != day or ticker not in by_ticker:
            raise ValueError(f"extra: чужой ключ {(row_day, ticker)}")
        source = row.get("source")
        if source not in PRIORITY:
            raise ValueError(f"extra: неизвестная поставка {(day, ticker)}")
        versions = supplements.setdefault(ticker, {})
        if source in versions:
            raise ValueError(f"extra: повтор источника {source} {(day, ticker)}")
        if any(field not in row for field in ("id", "ok64", "ok253")):
            raise ValueError(f"extra: нет поля сопоставления {(day, ticker)}")
        identity = row["id"]
        if identity is not None and (type(identity) not in (int, str) or identity == ""):
            raise ValueError(f"extra: некорректный id {(day, ticker)}")
        if any(row[field] is not None and type(row[field]) is not bool for field in ("ok64", "ok253")):
            raise ValueError(f"extra: некорректный признак сопоставления {(day, ticker)}")
        _check_values(row, (day, ticker), "extra")
        versions[source] = row
    return supplements


def _conflict(versions):
    return len({row["id"] for row in versions if row["id"] is not None}) > 1


def _allowed(field, source, row):
    if source == "early":
        return field in _CANDLES
    if field in _RETURNS:
        return row["ok253"] is True
    if field == _ATR:
        return row["ok64"] is True
    return True


def enrich(base, extra):
    """Вернуть новый срез с происхождением каждого из 11 полей."""
    if not isinstance(base, list) or not isinstance(extra, list):
        raise ValueError("base/extra: требуются списки строк")
    day, by_ticker = _base_rows(base)
    supplements = _extra_rows(extra, day, by_ticker)
    output = []
    for ticker, row in sorted(by_ticker.items()):
        by_source = supplements.get(ticker, {})
        versions = [] if _conflict(by_source.values()) else [(name, by_source[name]) for name in PRIORITY if name in by_source]
        values = {field: row["values"][field] for field in FIELDS}
        sources = {field: "base" if value is not None else UNKNOWN for field, value in values.items()}
        for field in FIELDS:
            if values[field] is not None:
                continue
            for name, supplement in versions:
                candidate = supplement["values"][field]
                if candidate is not None and _allowed(field, name, supplement):
                    values[field] = candidate
                    sources[field] = name
                    break
        output.append({"day": day, "ticker": ticker, "observed": row["observed"], "values": values, "sources": sources})
    return output
