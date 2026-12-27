"""Чистая операция price для одной номинальной отметки в целых центах"""

import re
from datetime import date
from fractions import Fraction


BP = 10_000
PHASES = ("signal", "close", "execution", "conditional_close")
FIELDS = frozenset(("op", "regime", "phase", "date", "scale", "cents"))
RATIO = re.compile(r"[+-]?[0-9]+(?:/[0-9]+)?")


def scale_fraction(value):
    """Читает положительную точную шкалу в формате целого или дроби"""
    if not isinstance(value, str) or not RATIO.fullmatch(value):
        raise ValueError("SCALE_NOT_INTEGER_OR_RATIO")
    try:
        scale = Fraction(value)
    except (ValueError, ZeroDivisionError) as error:
        raise ValueError("INVALID_SCALE") from error
    if scale <= 0:
        raise ValueError("NON_POSITIVE_SCALE")
    return scale


def valid_date(value):
    if not isinstance(value, str):
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def process(request):
    """Умножает собственную отметку фазы один раз и округляет к четному"""
    if not isinstance(request, dict) or request.get("op") != "price":
        return {"status": "STOP", "reason": "EXPECTED_PRICE_REQUEST"}
    if request.keys() - FIELDS:
        return {"status": "STOP", "reason": "UNEXPECTED_PRICE_FIELD"}
    regime = request.get("regime")
    if type(regime) is not int or regime not in (0, 1, 2):
        return {"status": "STOP", "reason": "INVALID_REGIME"}
    if request.get("phase") not in PHASES:
        return {"status": "STOP", "reason": "INVALID_PRICE_PHASE"}
    if not valid_date(request.get("date")):
        return {"status": "STOP", "reason": "INVALID_DATE"}
    try:
        scale = scale_fraction(request.get("scale"))
    except ValueError as error:
        return {"status": "STOP", "reason": str(error)}

    cents = request.get("cents")
    if cents is None:
        return {"status": "UNKNOWN", "reason": "SOURCE_PRICE_MISSING"}
    if type(cents) is not int or cents <= 0:
        return {"status": "STOP", "reason": "EXPECTED_POSITIVE_INTEGER_CENTS"}
    rounded = round(cents * scale)
    if rounded <= 0:
        return {"status": "STOP", "reason": "ROUNDED_PRICE_NOT_POSITIVE"}
    return {"status": "OK", "cents": rounded, "shift_bp": str(Fraction(BP * (rounded - cents), cents))}
