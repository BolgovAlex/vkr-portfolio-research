"""Перенос количества на одной сессии S04, без чтения цен и состояния счета"""

from datetime import date
from fractions import Fraction


def _check(row, fields):
    if not isinstance(row, dict) or not all(isinstance(row.get(k), str) for k in fields):
        raise ValueError("Ожидаются строковые поля S04")


def _identity(row):
    _check(row, ("signal", "issue", "date", "basis_failure"))
    issue, day, signal = row["issue"], row["date"], row["signal"]
    if not issue.isascii() or not issue.isdecimal() or str(int(issue)) != issue:
        raise ValueError("Неверный номер выпуска")
    if (date.fromisoformat(day).isoformat() != day
            or date.fromisoformat(signal).isoformat() != signal or signal >= day):
        raise ValueError("Неверные даты сигнала и сессии")
    if row["basis_failure"] not in ("0", "1"):
        raise ValueError("Неверный флаг изменения единицы")
    return issue, day


def _ratio(text):
    try:
        return Fraction(text)
    except ZeroDivisionError as exc:
        raise ValueError("Нулевой знаменатель коэффициента") from exc


def _action(rows, events):
    key = _identity(rows[0])
    signals = set()
    ambiguous = False
    for row in rows:
        if _identity(row) != key or row["signal"] in signals:
            raise ValueError("Нужны разные пути одного выпуска на одну сессию")
        signals.add(row["signal"])
        ambiguous |= row["basis_failure"] == "1"

    by_signal = {}
    for event in events:
        if _identity(event) != key or event["signal"] not in signals:
            raise ValueError("Событие за пределами данного ключа пути")
        _check(event, ("kind", "status", "factor"))
        ambiguous |= event["basis_failure"] == "1"
        if event["kind"] == "dividends":
            # Неопределенность выплаты сама по себе не меняет число акций
            if event["factor"] and _ratio(event["factor"]) != 1:
                ambiguous = True
            continue
        if event["kind"] != "splits":
            raise ValueError("Неизвестный тип события S04")
        signal = event["signal"]
        if (event["status"] != "quantity_split_with_document"
                or not event["factor"] or signal in by_signal):
            ambiguous = True
            continue
        factor = _ratio(event["factor"])
        ambiguous |= factor <= 0
        by_signal[signal] = factor

    # Одинаковые документы двух путей описывают одно действие до закрытия
    factors = set(by_signal.values())
    if ambiguous or len(factors) > 1:
        return None, False
    return (factors.pop(), True) if factors else (1, False)


def advance(rows, events, prior_factor):
    """На входе одна группа issue/date и масштаб до действия, на выходе масштаб после него"""
    if not isinstance(rows, (list, tuple)) or len(rows) not in (1, 2):
        raise ValueError("Нужны одна или две строки путей")
    if not isinstance(events, (list, tuple)):
        raise ValueError("Нужен список событий")
    if prior_factor is not None and (type(prior_factor) not in (int, Fraction)
                                     or prior_factor < 0):
        raise ValueError("Ожидается неотрицательное точное количество или None")
    split, documented = _action(rows, events)
    if split is None or prior_factor is None:
        return {"factor_after": None, "status": "UNKNOWN", "split": split}
    return {"factor_after": prior_factor * split,
            "status": "SPLIT" if documented else "SAME", "split": split}
