"""Подготовить состав и оценить имеющиеся акции на сигнале"""

import re
from datetime import date
from fractions import Fraction


MODELS = ("H", "B", "M")
MICRO_PER_CENT = 10_000


def positive_scale(value: object) -> Fraction:
    if not isinstance(value, str) or re.fullmatch(r"[+-]?[0-9]+(?:/[0-9]+)?", value) is None:
        raise ValueError("scale должна быть строкой целого числа или дроби")
    try:
        scale = Fraction(value)
    except (ValueError, ZeroDivisionError):
        raise ValueError("неверная дробь scale") from None
    if scale <= 0:
        raise ValueError("scale должна быть строго положительной")
    return scale


def signal_date(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def security_id(value: object) -> bool:
    return isinstance(value, str) and bool(value) and value == value.strip()


def stop(reason: str) -> dict:
    return {"status": "STOP", "reason": reason}


def process(request: dict) -> dict:
    """Вернуть порядок активных, обязательные выходы и оценку по готовым отметкам"""
    if not isinstance(request, dict) or request.get("op") != "signal":
        return stop("ожидается запрос signal")
    regime = request.get("regime")
    if type(regime) is not int or regime not in (0, 1, 2):
        return stop("regime должен быть целым 0, 1 или 2")
    if request.get("model") not in MODELS or not signal_date(request.get("signal")):
        return stop("неверная книга или дата сигнала")
    try:
        positive_scale(request.get("scale"))
    except ValueError as error:
        return stop(str(error))

    active = request.get("ids")
    if not isinstance(active, list) or not 1 <= len(active) <= 16 or not all(security_id(sid) for sid in active):
        return stop("ids должен содержать от одного до 16 кодов")
    if len(set(active)) != len(active):
        return stop("повторный код в ids")
    held = request.get("held")
    if not isinstance(held, dict) or not all(security_id(sid) and type(q) is int and q > 0 for sid, q in held.items()):
        return stop("held должен содержать только положительные целые остатки")
    marks = request.get("marks_cents")
    if not isinstance(marks, dict):
        return stop("marks_cents должен быть словарем")

    exits = sorted(held.keys() - set(active))
    missing, required = [], {}
    for sid in (*active, *exits):
        cents = marks.get(sid)
        if cents is None:
            missing.append(sid)
        elif type(cents) is not int or cents <= 0:
            return stop(f"отметка {sid} должна быть положительным целым числом центов")
        else:
            required[sid] = cents
    if missing:
        return {"status": "UNKNOWN", "reason": "нет требуемых отметок сигнала", "missing_ids": missing}
    stock_micro = MICRO_PER_CENT * sum(shares * required[sid] for sid, shares in held.items())
    return {"status": "OK", "active": list(active), "exits": exits, "marks_cents": required, "stock_micro": stock_micro}
