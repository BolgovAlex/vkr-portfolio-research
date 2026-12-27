"""Выбор производной цены после отдельного приема номинала"""

import re
from datetime import date
from fractions import Fraction


PHASES = ("signal", "close", "execution")
REGIMES = ("source", "0", "1", "2")
KEY_FIELDS = ("phase", "signal", "date", "security_id")
PRICE_FIELDS = ("source_cents", "m0_cents", "m1_cents", "m2_cents")
ROW_FIELDS = frozenset((*KEY_FIELDS, "status", *PRICE_FIELDS))
REQUEST_FIELDS = frozenset(("op", *KEY_FIELDS, "regime", "scale", "row", "nominal_cents"))
RATIO = re.compile(r"[+-]?[0-9]+(?:/[0-9]+)?")
INTEGER = re.compile(r"[0-9]+")


def failure(status, reason):
    return {"status": status, "reason": reason}


def valid_day(value):
    if not isinstance(value, str):
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def positive_scale(text):
    if not isinstance(text, str) or not RATIO.fullmatch(text):
        raise ValueError("SCALE_NOT_INTEGER_OR_RATIO")
    try:
        value = Fraction(text)
    except (ValueError, ZeroDivisionError) as error:
        raise ValueError("INVALID_SCALE") from error
    if value <= 0:
        raise ValueError("NON_POSITIVE_SCALE")
    return value


def positive_cents(text):
    if not isinstance(text, str) or not INTEGER.fullmatch(text):
        raise ValueError("EXPECTED_POSITIVE_INTEGER_PRICE")
    try:
        cents = int(text)
    except ValueError as error:
        raise ValueError("EXPECTED_POSITIVE_INTEGER_PRICE") from error
    if cents <= 0:
        raise ValueError("EXPECTED_POSITIVE_INTEGER_PRICE")
    return cents


def process(request):
    """Проверяет одну проекцию и выдает цену отдельно от исходного номинала"""
    if not isinstance(request, dict) or request.get("op") != "project":
        return failure("STOP", "EXPECTED_PROJECT_REQUEST")
    if request.keys() - REQUEST_FIELDS:
        return failure("STOP", "UNEXPECTED_PROJECT_FIELD")
    if REQUEST_FIELDS - request.keys():
        return failure("UNKNOWN", "PROJECT_FIELD_MISSING")
    phase, signal, day, issue = (request[name] for name in KEY_FIELDS)
    if phase == "conditional_close":
        return failure("STOP", "CONDITIONAL_REQUIRES_JOINT_ADMISSION")
    if phase not in PHASES:
        return failure("STOP", "INVALID_PRICE_PHASE")
    if not valid_day(signal) or not valid_day(day):
        return failure("STOP", "INVALID_DATE")
    if (phase == "signal" and day != signal) or (phase != "signal" and day <= signal):
        return failure("STOP", "PRICE_DATE_OUTSIDE_PHASE")
    if not isinstance(issue, str) or not issue or issue != issue.strip():
        return failure("STOP", "INVALID_SECURITY")
    regime = request["regime"]
    if regime not in REGIMES:
        return failure("STOP", "INVALID_REGIME")
    try:
        scale = positive_scale(request["scale"])
    except ValueError as error:
        return failure("STOP", str(error))
    if regime == "source" and scale != 1:
        return failure("STOP", "SOURCE_REQUIRES_UNIT_SCALE")

    nominal = request["nominal_cents"]
    if nominal is not None and (type(nominal) is not int or nominal <= 0):
        return failure("STOP", "EXPECTED_POSITIVE_NOMINAL_CENTS")
    row = request["row"]
    if row is None:
        return failure("UNKNOWN", "PRICE_PROJECTION_MISSING")
    if (not isinstance(row, dict) or row.keys() != ROW_FIELDS
            or any(not isinstance(value, str) for value in row.values())):
        return failure("STOP", "INVALID_PRICE_PROJECTION")
    if any(row[name] != request[name] for name in KEY_FIELDS):
        return failure("STOP", "PRICE_PROJECTION_KEY_CONFLICT")
    if row["status"] == "UNKNOWN":
        if nominal is not None or any(row[name] != "" for name in PRICE_FIELDS):
            return failure("STOP", "UNKNOWN_PROJECTION_HAS_PRICE")
        return failure("UNKNOWN", "SOURCE_PRICE_UNKNOWN")
    if row["status"] != "OK":
        return failure("STOP", "PRICE_PROJECTION_NOT_ADMITTED")

    try:
        prices = {name: positive_cents(row[name]) for name in PRICE_FIELDS}
    except ValueError as error:
        return failure("STOP", str(error))
    if nominal is None or prices["source_cents"] != nominal:
        return failure("STOP", "NOMINAL_CENTS_CONFLICT")

    projected = round(nominal * scale)
    if projected <= 0:
        return failure("STOP", "ROUNDED_PRICE_NOT_POSITIVE")
    selected = prices["source_cents"] if regime == "source" else prices[f"m{regime}_cents"]
    if selected != projected:
        return failure("STOP", "DERIVED_PRICE_CONFLICT")
    return {
        "status": "OK",
        "nominal_cents": nominal,
        "cents": selected,
        "quote_usd": f"{selected // 100}.{selected % 100:02d}",
    }
