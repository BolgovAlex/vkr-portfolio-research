"""Прямоугольная история изменений для состава текущего сигнала"""

from datetime import date
from itertools import pairwise
from math import isfinite

WINDOW = 60
OUTSIDE = "OUTSIDE"


def _month(day):
    if not isinstance(day, str):
        raise ValueError("Нужна дата YYYY-MM-DD")
    try:
        parsed = date.fromisoformat(day)
    except ValueError as exc:
        raise ValueError("Нужна дата YYYY-MM-DD") from exc
    if parsed.isoformat() != day:
        raise ValueError("Нужна дата YYYY-MM-DD")
    return 12 * parsed.year + parsed.month


def _ticker(ticker):
    return isinstance(ticker, str) and bool(ticker.strip())


def panel(starts, by_start, members) -> dict:
    """Вернуть 60 значений или состояний на каждую точную метку текущего состава"""
    if not isinstance(starts, (list, tuple)) or len(starts) != WINDOW:
        raise ValueError("Нужны ровно 60 дат начала интервалов")
    months = [_month(day) for day in starts]
    if any(right != left + 1 for left, right in pairwise(months)):
        raise ValueError("Даты starts должны образовать последовательные месяцы")
    if not isinstance(by_start, dict) or by_start.keys() != set(starts):
        raise ValueError("Ключи by_start должны совпадать с starts")
    if not isinstance(members, (set, frozenset)) or not all(map(_ticker, members)):
        raise ValueError("members должен быть множеством точных непустых меток")

    result = {ticker: [OUTSIDE] * WINDOW for ticker in sorted(members)}
    for index, start in enumerate(starts):
        records = by_start[start]
        if not isinstance(records, dict):
            raise ValueError(f"{start}: нужна карта меток")
        if not records:
            continue
        if index < WINDOW - 1:
            end = starts[index + 1]
        else:
            first = next(iter(records.values()))
            end = first.get("end") if isinstance(first, dict) else None
            if _month(end) != months[index] + 1:
                raise ValueError(f"{start}: конец должен быть в следующем месяце")
        for ticker, row in records.items():
            if not _ticker(ticker) or not isinstance(row, dict):
                raise ValueError(f"{start}: повреждена строка пары")
            if row.get("ticker") != ticker or row.get("start") != start or row.get("end") != end:
                raise ValueError(f"{start}: ключ или дата строки пары не совпадает с интервалом")
            if "factor" not in row:
                raise ValueError(f"{start}: отсутствует ключ factor")
            factor = row["factor"]
            if factor is not None:
                if type(factor) not in (int, float) or factor <= 0:
                    raise ValueError(f"{start}: factor должен быть положительным числом или None")
                if type(factor) is float and not isfinite(factor):
                    raise ValueError(f"{start}: factor должен быть конечным")
            history = result.get(ticker)
            if history is not None:
                history[index] = factor - 1 if factor is not None else None
    return result
