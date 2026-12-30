"""Дневная отметка выпуска и применимость к известному остатку."""

from datetime import date
from fractions import Fraction


def day(raw):
    if not isinstance(raw, str) or date.fromisoformat(raw).isoformat() != raw:
        raise ValueError("STOP требуется дата YYYY-MM-DD")
    return raw


def issue_number(raw):
    if not isinstance(raw, str) or not raw.isascii() or not raw.isdecimal() or int(raw) <= 0:
        raise ValueError("STOP неверный ключ выпуска")
    return int(raw)


def price(raw):
    if raw == "":
        return None
    if not isinstance(raw, str):
        raise ValueError("STOP цена должна быть строкой входной таблицы")
    try:
        value = Fraction(raw)
    except (ValueError, ZeroDivisionError) as error:
        raise ValueError("STOP неверная цена") from error
    if value <= 0:
        raise ValueError("STOP цена должна быть положительной")
    return value


def carry(rows, patch, units_known):
    """Вернуть отметки на общей сессии и отдельно оценимость остатка."""
    if type(units_known) is not bool:
        raise ValueError("STOP известность количества должна быть bool")
    if not isinstance(rows, (list, tuple)) or len(rows) not in (1, 2):
        raise ValueError("STOP требуется одна или две строки одной сессии")

    key = None
    signals = set()
    original = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("STOP строка пути должна быть словарем")
        identity = issue_number(row.get("issue")), day(row.get("date"))
        signal = day(row.get("signal"))
        if key is None:
            key = identity
        if key != identity or signal in signals or signal > identity[1]:
            raise ValueError("STOP несовместимые исходные строки сессии")
        signals.add(signal)
        old = price(row.get("old"))
        if old is not None:
            original.add(old)

    if patch is None:
        main = cta = next(iter(original)) if len(original) == 1 else None
    else:
        if not isinstance(patch, dict) or (issue_number(patch.get("issue")), day(patch.get("date"))) != key:
            raise ValueError("STOP поправка относится к другому выпуску или дате")
        main, cta = price(patch.get("main")), price(patch.get("cta_first"))
    return {"main": main, "cta_first": cta, "usable": units_known and main is not None,
            "usable_cta": units_known and cta is not None}
