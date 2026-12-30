"""Оценка остатка после сохраненной операции в номинале действующей акции."""

from datetime import date
from fractions import Fraction


MISSING = (None, "", "UNKNOWN")


def exact(value) -> Fraction | None:
    if value in MISSING:
        return None
    if type(value) not in (str, int, Fraction):
        raise ValueError(f"Недопустимый тип числа: {type(value).__name__}")
    try:
        return Fraction(value)
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError(f"Некорректное число: {value!r}") from exc


def iso_date(value: str) -> str:
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError(f"Некорректная дата: {value!r}")
    return value


def positive(value) -> Fraction | None:
    number = exact(value)
    if number is not None and number <= 0:
        raise ValueError(f"Ожидалась положительная величина: {value!r}")
    return number


def inspect_valuation(before, after, mark, *, carry_unknown=False):
    for quantity in (before, after):
        if quantity is not None and (type(quantity) is not int or quantity < 0):
            raise ValueError(f"Некорректное количество акций: {quantity!r}")
    unknown = dict(main_usd=None, cta_usd=None, status="UNKNOWN")
    if after == 0:
        return dict(main_usd=Fraction(0), cta_usd=Fraction(0), status="OK"), "NO_POSITION"
    if before is None or after is None:
        return unknown, "QUANTITY_UNKNOWN"
    if not mark:
        return unknown, "NO_MARK_ROW"

    paths = mark.get("paths")
    if type(paths) not in (str, int) or paths not in (0, 1, 2, "0", "1", "2"):
        raise ValueError(f"Некорректное число путей: {paths!r}")
    outside = str(paths) == "0"
    if outside != (mark.get("reason") == "OUTSIDE"):
        raise ValueError("Число путей противоречит OUTSIDE")
    main, cta = positive(mark.get("main")), positive(mark.get("cta_first"))
    if outside:
        if main is not None or cta is not None:
            raise ValueError("В строке OUTSIDE заполнена отметка")
        return unknown, "OUTSIDE"

    on = iso_date(mark.get("date"))
    start = mark.get("segment_start")
    first = mark.get("first_unknown")
    if start not in MISSING and iso_date(start) > on:
        raise ValueError("Дата отметки раньше начала участка")
    if first not in MISSING:
        first = iso_date(first)
        if start not in MISSING and first < start:
            raise ValueError("Разрыв единицы раньше начала участка")
    unit_unproved = (
        start in MISSING or first == "UNKNOWN" or
        (first not in MISSING and first <= on) or
        positive(mark.get("split")) is None or positive(mark.get("after")) is None
    )
    if unit_unproved:
        return unknown, "UNIT_UNKNOWN"
    if before > 0 and start == on:
        return unknown, "CARRY_AT_SEGMENT_START"
    if before > 0 and carry_unknown:
        return unknown, "UNIT_CARRY_UNKNOWN"

    result = dict(main_usd=after * main if main is not None else None,
                  cta_usd=after * cta if cta is not None else None,
                  status="OK" if main is not None and cta is not None else "UNKNOWN")
    if result["status"] == "UNKNOWN":
        return result, "PRICE_UNKNOWN"
    return result, "FRESH_SEGMENT" if before == 0 and start == on else "READY"


def valuation(before, after, mark):
    """Точная условная стоимость по каждой версии S04 или None."""
    return inspect_valuation(before, after, mark)[0]
