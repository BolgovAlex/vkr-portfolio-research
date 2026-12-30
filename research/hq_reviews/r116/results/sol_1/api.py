"""Оценка на общем закрытии двух исходных путей S04."""

from datetime import date
from fractions import Fraction


def day(value):
    if type(value) is not str:
        raise ValueError("STOP: отсутствует календарная дата")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as error:
        raise ValueError("STOP: неверная календарная дата") from error
    if parsed.isoformat() != value:
        raise ValueError("STOP: ожидается дата YYYY-MM-DD")
    return value


def session_key(row):
    if not isinstance(row, dict):
        raise ValueError("STOP: ожидается словарь полей строки")
    issue = row.get("issue")
    if type(issue) is not str or not issue.isascii() or not issue.isdecimal() or int(issue) <= 0:
        raise ValueError("STOP: неверный порядковый номер выпуска")
    return day(row.get("date")), int(issue)


def positive_price(row, field):
    raw = row.get(field)
    if type(raw) is not str:
        raise ValueError(f"STOP: отсутствует текстовое поле {field}")
    if raw == "":
        return None
    try:
        price = Fraction(raw)
    except (ValueError, ZeroDivisionError) as error:
        raise ValueError(f"STOP: неверная цена в поле {field}") from error
    if price <= 0:
        raise ValueError(f"STOP: цена в поле {field} должна быть положительной")
    return price


def seam(rows, patch):
    """Вернуть исходные цены, их разность и две оценки одной действующей акции."""
    if not isinstance(rows, (list, tuple)) or len(rows) != 2:
        raise ValueError("STOP: ожидаются две строки исходных путей")
    key = session_key(rows[0])
    if session_key(rows[1]) != key:
        raise ValueError("STOP: строки относятся к разным выпускам или сессиям")
    ordered = sorted((day(r.get("signal")), i) for i, r in enumerate(rows))
    if ordered[0][0] == ordered[1][0] or ordered[1][0] > key[0]:
        raise ValueError("STOP: ожидаются разные сигналы не позднее сессии")
    old, new = (positive_price(rows[i], "old") for _, i in ordered)
    delta = new - old if old is not None and new is not None else None
    if patch is not None:
        if session_key(patch) != key:
            raise ValueError("STOP: поправка относится к другому выпуску или сессии")
        main, cta = (positive_price(patch, field) for field in ("main", "cta_first"))
    else:
        marks = {price for price in (old, new) if price is not None}
        main = cta = marks.pop() if len(marks) == 1 else None
    return dict(
        old_path=old, new_path=new, delta=delta,
        bp=10000 * delta / old if delta is not None else None,
        common=main, cta_first=cta,
    )
