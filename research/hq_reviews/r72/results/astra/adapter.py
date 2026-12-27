"""Статическое отношение двух ценовых множителей, R72 Astra"""

from fractions import Fraction


def process(request) -> dict:
    """На входе уже выбранные цены в целых центах одной шкалы"""
    if not isinstance(request, dict) or request.get("op") != "relative":
        return {"status": "STOP", "reason": "нужна операция relative"}
    fields = ("x0", "x1", "y0", "y1")
    if any(field not in request for field in fields):
        return {"status": "STOP", "reason": "нет обязательного поля цены"}
    values = tuple(request[field] for field in fields)
    if any(c is not None and (type(c) is not int or c <= 0) for c in values):
        return {"status": "STOP", "reason": "цена должна быть целым положительным числом центов"}
    if None in values:
        return {"status": "UNKNOWN", "reason": "есть неизвестная цена"}
    x0, x1, y0, y1 = values
    ratio = Fraction(x1 * y0, x0 * y1)
    return {"status": "OK", "ratio": str(ratio), "sign": (ratio > 1) - (ratio < 1)}
