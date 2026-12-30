"""Потребность в отметке одной позиции на указанную дату."""

from datetime import date
from decimal import Decimal
from fractions import Fraction


UNKNOWN_FIELDS = (None, "", "UNKNOWN")


def exact_positive(value):
    """Положительная точная величина из таблицы или None для неизвестного поля."""
    if value in UNKNOWN_FIELDS:
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal, Fraction)):
        raise ValueError(f"Недопустимый тип точной величины: {type(value).__name__}")
    try:
        result = Fraction(value)
    except (ValueError, ZeroDivisionError, OverflowError) as exc:
        raise ValueError(f"Недопустимая точная величина: {value!r}") from exc
    if result <= 0:
        raise ValueError(f"Ожидалась положительная величина: {value!r}")
    return result


def _date(value):
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError(f"Некорректная дата: {value!r}")
    return value


def _assess(quantity, session, *, fresh):
    if quantity is None:
        return dict(needed=None, main_ready=None, cta_ready=None, reason="QUANTITY_UNKNOWN")
    if type(quantity) is not int or quantity < 0:
        raise ValueError(f"Недопустимое количество: {quantity!r}")
    if quantity == 0:
        return dict(needed=False, main_ready=True, cta_ready=True, reason="NO_POSITION")

    paths = session.get("paths")
    if type(paths) not in (str, int) or paths not in (0, 1, 2, "0", "1", "2"):
        raise ValueError(f"Некорректное число путей: {paths!r}")
    if (str(paths) == "0") != (session.get("reason") == "OUTSIDE"):
        raise ValueError("Число путей противоречит OUTSIDE")
    main = exact_positive(session.get("main"))
    cta = exact_positive(session.get("cta_first"))
    if str(paths) == "0" and (main is not None or cta is not None):
        raise ValueError("У строки OUTSIDE заполнена отметка")

    on = _date(session.get("date"))
    start = session.get("segment_start")
    first = session.get("first_unknown")
    split = exact_positive(session.get("split"))
    after = exact_positive(session.get("after"))
    if start not in UNKNOWN_FIELDS:
        start = _date(start)
        if start > on:
            raise ValueError("Дата раньше начала покрытия")
    if first not in UNKNOWN_FIELDS:
        first = _date(first)
        if start not in UNKNOWN_FIELDS and first < start:
            raise ValueError("Разрыв единицы раньше начала покрытия")

    result = dict(needed=True, main_ready=None, cta_ready=None)
    if str(paths) == "0":
        return dict(result, reason="OUTSIDE")
    if start in UNKNOWN_FIELDS or split is None or after is None:
        return dict(result, reason="UNIT_UNKNOWN")
    if first not in UNKNOWN_FIELDS and first <= on:
        return dict(result, reason="UNIT_UNKNOWN")
    if start == on and not fresh:
        return dict(result, reason="SEGMENT_START")

    reason = "READY"
    if main is None or cta is None:
        reason = session.get("reason")
        if reason in (None, "", "PATH"):
            reason = "PRICE_UNKNOWN"
    return dict(result, main_ready=True if main is not None else None,
                cta_ready=True if cta is not None else None, reason=reason)


def need(quantity, session):
    """Готовность двух отметок до проверки нового входа на границе участка."""
    return _assess(quantity, session, fresh=False)


def need_fresh_entry(quantity, session):
    """Та же проверка после внешнего подтверждения входа с нуля в эту дату."""
    return _assess(quantity, session, fresh=True)
