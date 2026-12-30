"""Календарное изменение отдельного скорректированного ряда S03"""

from datetime import date
from math import isfinite


def _day(raw, field):
    if not isinstance(raw, str):
        raise ValueError(f"{field}: нужна дата ISO")
    try:
        day = date.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError(f"{field}: невозможная дата") from exc
    if day.isoformat() != raw:
        raise ValueError(f"{field}: нужна дата ГГГГ-ММ-ДД")
    return day


def exact(row):
    """Вернуть исходное изменение S03 в долях или конкретную причину пропуска"""
    if not isinstance(row, dict):
        raise ValueError("row: нужен словарь")
    ticker = row.get("ticker")
    if not isinstance(ticker, str) or not ticker.strip():
        raise ValueError("ticker: нужна точная архивная метка")
    start = _day(row.get("start"), "start")
    end = _day(row.get("end"), "end")
    if 12 * (end.year - start.year) + end.month - start.month != 1:
        raise ValueError("start/end: нужны соседние месяцы")
    n = row.get("sessions")
    if type(n) is not int or not 1 <= n <= (end - start).days:
        raise ValueError("sessions: невозможно число сессий в (start, end]")
    for name in ("start_seen", "crossing"):
        if type(row.get(name)) is not bool:
            raise ValueError(f"{name}: нужен bool")
    if row.get("end_status") not in ("SEEN", "NO_CLOSE", "OUTSIDE"):
        raise ValueError("end_status: неизвестная категория")
    if "endpoint" not in row:
        raise ValueError("endpoint: нет поля")
    x = row["endpoint"]
    if x is not None and (type(x) not in (int, float) or x <= -1 or
                          (isinstance(x, float) and not isfinite(x))):
        raise ValueError("endpoint: нужно конечное изменение больше -1 либо None")

    # Сначала причины, не зависящие от длины месяца. Последний отказ
    # выделяет ровно те подстановки, которые ошибочны из-за календаря
    if not row["start_seen"]:
        reason = "START_NO_CLOSE"
    elif row["end_status"] == "OUTSIDE":
        reason = "END_OUTSIDE"
    elif row["end_status"] == "NO_CLOSE":
        reason = "END_NO_CLOSE"
    elif row["crossing"]:
        reason = "CROSSING"
    elif x is None:
        reason = "NO_ENDPOINT"
    elif n != 21:
        reason = "NOT_21_SESSIONS"
    else:
        # В momentum_21 единица уже вычтена
        return {"value": x, "reason": "OK"}
    return {"value": None, "reason": reason}
