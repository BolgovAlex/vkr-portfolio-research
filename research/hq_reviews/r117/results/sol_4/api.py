"""Что еще нужно установить по цене и единице в одной сессии S04."""

from datetime import date
from fractions import Fraction

PRIMARY_CLOSE = "PRIMARY_CLOSING_PRICE"
DATED_UNIT = "DATED_UNIT_CONVERSION"
PRICE_AVAILABLE = {"PATH", "CTA_GAP", "CTA_OVERLAP", "VALUATION"}
PRICE_UNRESOLVED = {"CTA_VS_PATH", "PATH_CONFLICT", "CTA_CONFLICT", "AUX_CONFLICT", "NO_MARK"}


def day(raw):
    if not isinstance(raw, str):
        raise ValueError("STOP требуется дата YYYY-MM-DD")
    value = date.fromisoformat(raw)
    if value.isoformat() != raw:
        raise ValueError("STOP требуется дата YYYY-MM-DD")
    return raw


def positive(raw):
    if not isinstance(raw, str):
        raise ValueError("STOP требуется число из CSV")
    if raw in ("", "UNKNOWN"):
        return None
    try:
        value = Fraction(raw)
    except ZeroDivisionError as exc:
        raise ValueError("STOP некорректная дробь") from exc
    if value <= 0:
        raise ValueError("STOP требуется положительное число")
    return value


def address(row, date_field="date"):
    try:
        date_key = day(row[date_field])
        issue = int(row["issue"])
    except (KeyError, TypeError) as exc:
        raise ValueError("STOP нет ключа выпуска и даты") from exc
    if issue <= 0:
        raise ValueError("STOP неверный номер выпуска")
    return issue, date_key


def evidence(session):
    """Вернуть требования S04 к выбранной сессии до учета состояния отдельной книги."""
    issue, observed_day = address(session)
    try:
        paths = int(session["paths"])
        reason = session["reason"]
        price = positive(session["main"])
        after = positive(session["after"])
        root = session["first_unknown"]
        segment = session["segment_start"]
    except (KeyError, TypeError) as exc:
        raise ValueError("STOP структура строки session") from exc
    if paths == 0:
        if reason != "OUTSIDE" or any((price, after, root, segment)):
            raise ValueError(f"STOP противоречивое покрытие выпуска {issue}")
        return {
            "reason": reason, "price_needed": None, "unit_needed": None,
            "outside": True, "distinguishing_fields": [],
        }
    if paths not in (1, 2) or not isinstance(reason, str) or reason not in PRICE_AVAILABLE | PRICE_UNRESOLVED:
        raise ValueError("STOP неизвестное покрытие или причина session")
    if (reason in PRICE_AVAILABLE) != (price is not None):
        raise ValueError("STOP причина и цена расходятся")
    if segment and day(segment) > observed_day:
        raise ValueError("STOP участок покрытия начинается в будущем")
    if root and (day(root) > observed_day or (segment and root < segment)):
        raise ValueError("STOP дата разрыва вне участка")

    price_needed = price is None
    unit_needed = True if root else False if after is not None and segment else None
    return {
        "reason": reason,
        "price_needed": price_needed,
        "unit_needed": unit_needed,
        "outside": False,
        "distinguishing_fields": [
            field for field, needed in ((PRIMARY_CLOSE, price_needed), (DATED_UNIT, unit_needed)) if needed
        ],
    }
