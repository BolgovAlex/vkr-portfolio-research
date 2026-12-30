"""Датированная история месячных пар R125"""

from collections.abc import Mapping
from datetime import date


END_STATUSES = ("SEEN", "NO_CLOSE", "OUTSIDE")


def _month(day: str) -> int:
    if isinstance(day, str):
        try:
            parsed = date.fromisoformat(day)
        except ValueError:
            pass
        else:
            if parsed.isoformat() == day:
                return parsed.year * 12 + parsed.month
    raise ValueError("Нужна точная дата ISO без времени")


def window_pairs(asof: str, calendar: list[str]) -> list[tuple[str, str]]:
    """Вернуть 60 соседних пар закрытий, завершившихся до asof"""
    month = _month(asof)
    if not isinstance(calendar, (list, tuple)) or not calendar or calendar[-1] != asof:
        raise ValueError("Календарь должен заканчиваться точной датой сигнала")
    months = [_month(day) for day in calendar]
    if any(right <= left for left, right in zip(months, months[1:])):
        raise ValueError("Повтор месяца или нарушение порядка календаря")
    if months[-62:] != list(range(month - 61, month + 1)):
        raise ValueError("Не хватает последовательных закрытий до сигнала")
    return list(zip(calendar[-62:-2], calendar[-61:-1], strict=True))


def _validate_pair(start, end, rows):
    if not isinstance(rows, Mapping):
        raise ValueError(f"Неверный формат среза {start}")
    for label, row in rows.items():
        if not isinstance(label, str) or not label or not isinstance(row, Mapping):
            raise ValueError(f"Неверная структура строки {start}")
        if row.get("ticker") != label or row.get("start") != start or row.get("end") != end:
            raise ValueError(f"Некорректный ключ пары {start}/{end} {label}")
        if type(row.get("start_seen")) is not bool or row.get("end_status") not in END_STATUSES:
            raise ValueError(f"Некорректная наблюдаемость пары {start}/{end} {label}")


def trail(asof: str, calendar: list[str], by_start: dict, ticker: str) -> list[dict]:
    """Вернуть исходную строку при наличии точной метки в стартовом составе"""
    if not isinstance(ticker, str) or not ticker:
        raise ValueError("Нужна непустая архивная метка")
    intervals = window_pairs(asof, calendar)
    if not isinstance(by_start, Mapping) or by_start.keys() != {start for start, _ in intervals}:
        raise ValueError("Нужны ровно 60 стартов окна до месяца, предшествующего сигналу")
    result = []
    for start, end in intervals:
        rows = by_start[start]
        _validate_pair(start, end, rows)
        row = rows.get(ticker)
        result.append(dict(
            start=start, end=end, ticker=ticker, status="OUTSIDE" if row is None else "PRESENT", row=row,
        ))
    return result
