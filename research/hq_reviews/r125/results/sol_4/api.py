"""Проверка месячной пары закрытий из новой поставки R125."""

from datetime import date
from math import isfinite

SOURCES = frozenset(("yahoo", "tiingo", "wiki"))
UNAVAILABLE = frozenset(("MISSING", "EXCLUDED", "INVALID"))
SOURCE_STATES = SOURCES | UNAVAILABLE
END_STATES = frozenset(("SEEN", "NO_CLOSE", "OUTSIDE"))
GENERAL_REASONS = ("START_NO_CLOSE", "END_OUTSIDE", "END_NO_CLOSE", "EVENT_CROSSING")
KEYS = ("start", "end", "ticker", "start_seen", "end_status", "left", "right", "crossing", "factor")


def _day(raw):
    if not isinstance(raw, str):
        raise ValueError("row: дата должна быть строкой ISO")
    try:
        day = date.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError("row: некорректная дата ISO") from exc
    if day.isoformat() != raw:
        raise ValueError("row: некорректная дата ISO")
    return day


def _check(row):
    if not isinstance(row, dict) or any(key not in row for key in KEYS):
        raise ValueError("row: отсутствует обязательное поле пары")
    start, end = _day(row["start"]), _day(row["end"])
    if (end.year - start.year) * 12 + end.month - start.month != 1:
        raise ValueError("row: концы пары должны принадлежать смежным месяцам")
    if not isinstance(row["ticker"], str) or not row["ticker"]:
        raise ValueError("row: отсутствует архивная метка")
    if type(row["start_seen"]) is not bool or type(row["crossing"]) is not bool:
        raise ValueError("row: некорректный логический признак")
    if not isinstance(row["end_status"], str) or row["end_status"] not in END_STATES:
        raise ValueError("row: некорректное состояние конечного закрытия")
    for field in ("left", "right"):
        state = row[field]
        if not isinstance(state, str) or state not in SOURCE_STATES:
            raise ValueError(f"row.{field}: неизвестное состояние поставщика")
    factor = row["factor"]
    if factor is not None:
        try:
            valid = type(factor) in (float, int) and isfinite(factor) and factor > 0
        except OverflowError:
            valid = False
        if not valid:
            raise ValueError("row.factor: требуется положительное конечное число")


def _common_reason(row):
    if not row["start_seen"]:
        return "START_NO_CLOSE"
    if row["end_status"] != "SEEN":
        return "END_" + row["end_status"]
    if row["crossing"]:
        return "EVENT_CROSSING"
    return None


def _source_reason(left, right):
    if left in UNAVAILABLE or right in UNAVAILABLE:
        left_status = left if left in UNAVAILABLE else "OK"
        right_status = right if right in UNAVAILABLE else "OK"
        return f"PRICE_LEFT_{left_status}_RIGHT_{right_status}"
    if left != right:
        return "PROVIDER_MISMATCH"
    return "OK"


def change(row):
    """Вернуть изменение новой серии в долях и причину его допуска."""
    _check(row)
    reason = _common_reason(row) or _source_reason(row["left"], row["right"])
    factor = row["factor"]
    if (factor is not None) != (reason == "OK"):
        raise ValueError(f"row.factor: наличие противоречит допуску {reason}")
    return {"value": None if factor is None else float(factor) - 1.0, "reason": reason}
