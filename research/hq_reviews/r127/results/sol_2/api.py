"""Условная дневная оценка S04 в базе запрошенного якоря"""

from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from fractions import Fraction
from math import isfinite


QUOTE = "conditional_nominal_vendor_close"


def _date(value):
    try:
        if date.fromisoformat(value).isoformat() == value:
            return value
    except (TypeError, ValueError):
        pass
    raise ValueError("Нужна точная дата ISO")


def _positive(value):
    if isinstance(value, Decimal):
        return value.is_finite() and value > 0
    if isinstance(value, float):
        return isfinite(value) and value > 0
    return isinstance(value, (int, Fraction)) and not isinstance(value, bool) and value > 0


def nominal(row):
    """Проверить цену и собственный статус одной строки S04"""
    quote, price = row["quote"], row["price"]
    if quote == "unresolved_price_basis" or row.get("basis_failure") is True:
        return None, "UNKNOWN_BASIS"
    if quote == "invalid_or_missing_archive_bar":
        return None, "MISSING_ARCHIVE_BAR"
    if quote != QUOTE:
        return None, "UNQUALIFIED_QUOTE"
    if not _positive(price):
        return None, "INVALID_PRICE"
    return price, "OK"


def daily(anchor: str, security_id: str, days: list[str], rows: list[dict]) -> dict:
    """Вернуть по строке результата на сессию, сохраняя различие якорей"""
    _date(anchor)
    if not isinstance(security_id, str) or not security_id:
        raise ValueError("Нужен точный ключ выпуска")
    if not isinstance(days, (list, tuple)) or not isinstance(rows, (list, tuple)):
        raise ValueError("Ожидаются последовательности сессий и строк")
    ordered = [anchor, *(_date(day) for day in days)]
    if any(left >= right for left, right in zip(ordered, ordered[1:])):
        raise ValueError("Сессии должны идти по возрастанию после якоря без повторов")

    expected = set(days)
    indexed = {}
    overlap = set()
    for row in rows:
        if not isinstance(row, Mapping) or not {"anchor", "security_id", "date", "kind", "price", "quote"} <= row.keys():
            raise ValueError("Некорректная структура строки S04")
        owner, day, kind = _date(row["anchor"]), _date(row["date"]), row["kind"]
        if row["security_id"] != security_id or day not in expected or owner >= day:
            raise ValueError(f"Чужой выпуск, якорь или сессия вне префикса {day}")
        if kind not in ("entry", "path"):
            raise ValueError(f"Неизвестный вид строки на {day}")
        if owner == anchor and kind == "entry" and day != days[0]:
            raise ValueError(f"Назначение вне первой сессии {day}")
        key = owner, day, kind
        if key in indexed:
            raise ValueError(f"Дубль ключа {owner} {day} {kind}")
        indexed[key] = row
        if owner != anchor:
            overlap.add(day)

    if not days:
        return {}
    first = days[0]
    entry = indexed.get((anchor, first, "entry"))
    result = {}
    observed = {day for _, day, _ in indexed}
    seen = False
    for day in days:
        seen = seen or day in observed
        path = indexed.get((anchor, day, "path"))
        if entry is None:
            price, reason = None, "NO_ASSIGNMENT" if seen else "NO_ROWS_IN_PREFIX"
        elif path is None:
            price, reason = None, "MISSING_PATH"
        elif day == first and (entry["quote"], entry["price"]) != (path["quote"], path["price"]):
            price, reason = None, "ENTRY_PATH_CONFLICT"
        else:
            price, reason = nominal(path)
        result[day] = {"price": price, "overlap": day in overlap, "reason": reason, "trading": "UNKNOWN"}
    return result
