"""Сопоставление на одном закрытии, без чтения файлов и вызова стратегии"""

from datetime import date
from fractions import Fraction


def _fields(row, keys):
    if not isinstance(row, dict) or not all(isinstance(row.get(k), str) for k in keys):
        raise ValueError("Ожидаются строковые поля проекции R117")


def _day(s):
    if date.fromisoformat(s).isoformat() != s:
        raise ValueError("Ожидается дата YYYY-MM-DD")
    return s


def _integer(s):
    if not s.isascii() or not s.isdecimal():
        raise ValueError("Ожидается целое неотрицательное число")
    return int(s)


def positive(s):
    if not s:
        return None
    try:
        value = Fraction(s)
    except ZeroDivisionError as exc:
        raise ValueError("Нулевой знаменатель") from exc
    if value <= 0:
        raise ValueError("Ожидается положительное число либо пустое поле")
    return value


def exposure(lot, session):
    """baseline - оценка закрывающего остатка в USD по сохраненной цене R68"""
    _fields(lot, ("issue", "date", "model", "prior", "current", "close_cents"))
    _fields(session, ("issue", "date", "paths", "reason", "segment_start",
                      "first_unknown", "after", "split", "main", "cta_first"))
    day = _day(lot["date"])
    if (day != session["date"] or lot["issue"] != session["issue"]
            or not _integer(lot["issue"]) or lot["model"] not in ("H", "B", "M")):
        raise ValueError("Неверная связь позиции и сессии")
    if (session["paths"] not in ("0", "1", "2") or
            (session["paths"] == "0") != (session["reason"] == "OUTSIDE")):
        raise ValueError("Несовместимые признаки покрытия")
    qty = _integer(lot["current"]) if lot["current"] else None
    prior = _integer(lot["prior"]) if lot["prior"] else None
    result: dict = dict(qty=qty, baseline=None, main_delta=None, cta_delta=None,
                        status="UNKNOWN_QTY")
    if qty is None:
        return result
    if qty == 0:
        return dict(qty=0, baseline=0, main_delta=0, cta_delta=0,
                    status="CLOSED" if prior else "FLAT")
    if lot["close_cents"]:
        cents = _integer(lot["close_cents"])
        if cents == 0:
            raise ValueError("Цена R68 не может быть нулевой")
        result["baseline"] = Fraction(qty * cents, 100)
    if session["paths"] == "0":
        result["status"] = "OUTSIDE"
        return result

    # Для прежнего остатка начало участка сегодня не доказывает перенос
    start, failure = session["segment_start"], session["first_unknown"]
    if start and _day(start) > day:
        raise ValueError("Начало покрытия позднее сессии")
    if (prior is None or not start or (start == day and prior != 0)
            or (failure and _day(failure) <= day)
            or positive(session["split"]) is None or positive(session["after"]) is None):
        result["status"] = "UNKNOWN_UNIT"
        return result
    result["status"] = "UNKNOWN_PRICE"
    if result["baseline"] is not None:
        for target, name in (("main_delta", "main"), ("cta_delta", "cta_first")):
            value = positive(session[name])
            if value is not None:
                result[target] = qty * value - result["baseline"]
        if result["main_delta"] is not None and result["cta_delta"] is not None:
            result["status"] = "OK"
    return result


def boundary(gap, dq, price, alternatives):
    """Одна общая цена при неизменных прочих компонентах разности NAV"""
    if (type(gap) not in (int, Fraction) or type(dq) is not int
            or type(price) not in (int, Fraction) or price <= 0):
        raise ValueError("Нужны точные разность, количества и положительная цена")
    observed = {price}
    for other in alternatives:
        if other is None:
            continue
        if type(other) not in (int, Fraction) or other <= 0:
            raise ValueError("Некорректная альтернатива цены")
        observed.add(other)
    gaps = {gap + dq * (p - price) for p in observed}
    result: dict = dict(gap=gap, dq=dq, price=price, usd_per_bp=Fraction(dq * price, 10000),
                  moves=len(observed)-1, price_min=min(observed), price_max=max(observed),
                  gap_min=min(gaps), gap_max=max(gaps), observed_tie=0 in gaps,
                  observed_reversal=any(gap * g < 0 for g in gaps))
    if dq == 0:
        result.update(move="", bp="", tie_price="", admissible="", cent_move="",
                      reverse_side="ALWAYS_TIED" if gap == 0 else "CONSTANT")
        return result
    move = Fraction(-gap, dq)
    tie = price + move
    side = "NONE"
    step = ""
    if not gap:
        side = "TIED_AT_BASE"
    elif tie > 0:
        side = "ABOVE" if move > 0 else "BELOW"
        # Строгое пересечение на сетке приращений в целых центах
        cents = (abs(move) * 100 // 1 + 1) * (1 if move > 0 else -1)
        if price + Fraction(cents, 100) > 0:
            step = cents
    result.update(move=move, bp=10000 * move / price, tie_price=tie,
                  admissible=tie > 0, reverse_side=side, cent_move=step)
    return result
