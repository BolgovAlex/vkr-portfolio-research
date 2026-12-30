"""Датированные окна и история точной архивной метки"""

from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from importlib.util import module_from_spec, spec_from_file_location
from math import isfinite
from numbers import Real
from pathlib import Path


_spec = spec_from_file_location("r124_tape", Path(__file__).resolve().parents[2] / "tape.py")
assert _spec is not None and _spec.loader is not None
tape = module_from_spec(_spec)
_spec.loader.exec_module(tape)
FIELDS = tape.FIELDS
_FIELD_SET = frozenset(FIELDS)


def _month(day: str) -> int:
    if isinstance(day, str):
        try:
            parsed = date.fromisoformat(day)
        except ValueError:
            pass
        else:
            if parsed.isoformat() == day:
                return parsed.year * 12 + parsed.month
    raise ValueError(f"Некорректная дата ISO {day!r}")


def _months(days: list[str]) -> list[int]:
    if not isinstance(days, (list, tuple)):
        raise ValueError("Ожидается список дат")
    months = [_month(day) for day in days]
    if any(right <= left for left, right in zip(months, months[1:])):
        raise ValueError("Даты должны идти по возрастанию без повтора месяца")
    return months


def window(days: list[str], asof: str) -> list[str]:
    """Вернуть 60 закрытий от месяца сигнала минус 61 до минус 2"""
    signal_month = _month(asof)
    if not isinstance(days, (list, tuple)) or not days or days[-1] != asof:
        raise ValueError("Префикс должен заканчиваться точной датой сигнала")
    months = _months(days)
    if months[-62:] != list(range(signal_month - 61, signal_month + 1)):
        raise ValueError("Неполный календарь предыстории или пропущен месяц перед сигналом")
    return list(days[-62:-2])


def _known_number(value) -> bool:
    if isinstance(value, Decimal):
        return value.is_finite()
    if isinstance(value, float):
        return isfinite(value)
    return isinstance(value, Real) and not isinstance(value, bool)


def _check_row(day: str, ticker: str, row) -> None:
    if not isinstance(row, Mapping) or row.get("day") != day or row.get("ticker") != ticker:
        raise ValueError(f"Ключ строки не совпадает с ключом среза {day} {ticker}")
    values = row.get("values")
    if type(row.get("observed")) is not bool or not isinstance(values, Mapping):
        raise ValueError(f"Некорректная структура строки {day} {ticker}")
    if values.keys() != _FIELD_SET:
        raise ValueError(f"У строки {day} {ticker} должен быть точный набор из 11 полей")
    if any(value is not None and not _known_number(value) for value in values.values()):
        raise ValueError(f"Некорректное числовое значение в строке {day} {ticker}")


def _check_ticker(ticker: str) -> None:
    if not isinstance(ticker, str) or not ticker:
        raise ValueError("Ожидается непустая архивная метка")


def observation(day: str, ticker: str, row: Mapping | None) -> dict:
    if row is None:
        return dict(day=day, ticker=ticker, state="OUTSIDE", observed=None, values=None)
    values = {field: row["values"][field] for field in FIELDS}
    known = sum(value is not None for value in values.values())
    state = "EMPTY" if known == 0 else "FULL" if known == len(FIELDS) else "PARTIAL"
    return dict(day=day, ticker=ticker, state=state, observed=row["observed"], values=values)


def series(window_dates: list[str], rows_by_day: dict, ticker: str) -> list[dict]:
    """Вернуть историю одной метки с явным состоянием на каждую дату окна"""
    _check_ticker(ticker)
    months = _months(window_dates)
    if len(months) != 60 or months[-1] - months[0] != 59:
        raise ValueError("Окно должно содержать 60 последовательных месячных дат")
    if not isinstance(rows_by_day, Mapping) or rows_by_day.keys() != set(window_dates):
        raise ValueError("Набор дат срезов должен совпадать с окном")
    result = []
    for day in window_dates:
        rows = rows_by_day[day]
        if not isinstance(rows, Mapping):
            raise ValueError(f"Некорректный срез {day}")
        for key, row in rows.items():
            _check_ticker(key)
            _check_row(day, key, row)
        result.append(observation(day, ticker, rows.get(ticker)))
    return result
