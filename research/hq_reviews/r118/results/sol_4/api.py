"""Проверка лимита по двум условным ценам собственной сессии."""

from datetime import date
from fractions import Fraction
from typing import TypedDict


class LimitCheck(TypedDict):
    r80_ok: bool | None
    s04_ok: bool | None
    r80_price: Fraction | None
    s04_price: Fraction | None


def day(raw):
    if not isinstance(raw, str):
        raise ValueError("STOP требуется дата YYYY-MM-DD")
    parsed = date.fromisoformat(raw)
    if parsed.isoformat() != raw:
        raise ValueError("STOP требуется дата YYYY-MM-DD")
    return raw


def issue_id(row):
    raw = row["issue"]
    if not isinstance(raw, str) or not raw.isascii() or not raw.isdigit():
        raise ValueError("STOP номер выпуска")
    issue = int(raw)
    if issue <= 0:
        raise ValueError("STOP номер выпуска")
    return issue


def positive_usd(raw):
    if not isinstance(raw, str):
        raise ValueError("STOP ожидается цена из CSV")
    if raw in ("", "UNKNOWN"):
        return None
    try:
        price = Fraction(raw)
    except (TypeError, ZeroDivisionError) as exc:
        raise ValueError("STOP некорректная цена") from exc
    if price <= 0:
        raise ValueError("STOP цена должна быть положительной")
    return price


def r80_price(row, phase):
    rows = row[f"{phase}_rows"]
    if not isinstance(rows, str):
        raise ValueError("STOP ожидается число строк R80 из CSV")
    if rows in ("", "UNKNOWN"):
        return None
    count = int(rows)
    if count < 0:
        raise ValueError("STOP отрицательное число наблюдений R80")
    if count != 1 or row[f"{phase}_status"] != "CONDITIONAL":
        return None
    raw = row[f"{phase}_cents"]
    if not isinstance(raw, str):
        raise ValueError("STOP ожидаются целые центы R80 из CSV")
    if raw in ("", "UNKNOWN"):
        return None
    cents = int(raw)
    return Fraction(cents, 100) if cents > 0 else None


def s04_price(mark):
    if not mark:
        return None
    paths = int(mark["paths"])
    price = positive_usd(mark["main"])
    if paths == 0:
        if mark["reason"] != "OUTSIDE" or price is not None:
            raise ValueError("STOP противоречивое покрытие S04")
    elif paths not in (1, 2) or mark["reason"] == "OUTSIDE":
        raise ValueError("STOP покрытие S04")
    return price


def nominal_pass(sent, limit, price):
    return price <= limit if sent > 0 else price >= limit


def check(sent, limit, active, mark) -> LimitCheck:
    """Вернуть цены и условную проверку той же заявки на следующей сессии."""
    if type(sent) is not int or sent == 0 or not isinstance(limit, Fraction) or limit <= 0:
        raise ValueError("STOP требуется ненулевая подача и положительный лимит Fraction")
    if not isinstance(active, dict) or (mark is not None and not isinstance(mark, dict)):
        raise ValueError("STOP ожидаются словари active и marks")

    try:
        issue = issue_id(active)
        signal, execution = day(active["signal"]), day(active["execution"])
        if signal >= execution or active["active"] not in ("0", "1"):
            raise ValueError("STOP фаза active")
        if mark and (issue_id(mark), day(mark["date"])) != (issue, execution):
            raise ValueError("STOP отметка S04 принадлежит другой сессии или выпуску")
        r80 = r80_price(active, "close")
        s04 = s04_price(mark)
        unknown_basis = mark["first_unknown"] if mark else ""
        if unknown_basis and day(unknown_basis) > execution:
            raise ValueError("STOP дата ошибки единицы следует за исполнением")
        return {
            "r80_ok": nominal_pass(sent, limit, r80) if r80 is not None else None,
            "s04_ok": nominal_pass(sent, limit, s04) if s04 is not None and not unknown_basis else None,
            "r80_price": r80,
            "s04_price": s04,
        }
    except (KeyError, TypeError) as exc:
        raise ValueError("STOP структура active или marks") from exc
