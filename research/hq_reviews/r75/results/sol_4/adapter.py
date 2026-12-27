"""Привязка принятой номинальной строки к отдельной цене закрытия"""

import json
from datetime import date
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from typing import Any, NoReturn


SOURCES = ("closes", "execution")
FIELDS = frozenset(("op", "signal", "date", "first", *SOURCES, "projected"))
PROJECTION_FIELDS = frozenset(("nominal_cents", "cents"))


class QuoteIssue(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(reason)
        self.status = status
        self.key = key


def stop(key, reason) -> NoReturn:
    raise QuoteIssue("STOP", key, reason)


def canonical_digest(value):
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return sha256(canonical.encode("utf-8")).hexdigest()


def valid_date(value):
    if not isinstance(value, str):
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def usd_cents(value, key):
    if not isinstance(value, str):
        stop(key, "INVALID_NOMINAL_PRICE_FIELD")
    try:
        price = Decimal(value)
    except InvalidOperation as error:
        raise QuoteIssue("STOP", key, "INVALID_NOMINAL_PRICE_FIELD") from error
    if not price.is_finite() or price <= 0:
        stop(key, "NONPOSITIVE_OR_NONFINITE_NOMINAL")
    numerator, denominator = price.as_integer_ratio()
    cents, remainder = divmod(numerator * 100, denominator)
    if remainder:
        stop(key, "NONINTEGER_NOMINAL_CENTS")
    return cents


def source_rows(rows, source, signal, day):
    if not isinstance(rows, list):
        stop(source, "EXPECTED_SOURCE_ROW_LIST")
    nominal = {}
    checksums = {}
    for row in rows:
        if not isinstance(row, dict) or any(not isinstance(field, str) for field in row):
            stop(source, "INVALID_SOURCE_ROW")
        issue = row.get("security_id")
        key = f"{source}/{signal}/{day}/{issue}"
        if not isinstance(issue, str) or not issue or issue != issue.strip() or "/" in issue:
            stop(key, "INVALID_SECURITY")
        if row.get("signal") != signal or row.get("date") != day:
            stop(key, "SOURCE_OUTSIDE_REQUESTED_DATE")
        if issue in nominal:
            stop(key, "DUPLICATE_SOURCE_KEY")
        status = row.get("admissible")
        if status == "UNKNOWN":
            nominal[issue] = None
        elif status == "OK":
            raw = usd_cents(row.get("source_close_usd"), key)
            accepted = usd_cents(row.get("admissible_close_usd"), key)
            if raw != accepted:
                stop(key, "SOURCE_NOMINAL_CONFLICT")
            nominal[issue] = raw
        else:
            stop(key, "SOURCE_STATUS_NOT_ADMITTED")
        try:
            checksums[issue] = canonical_digest(row)
        except (TypeError, ValueError, UnicodeError) as error:
            raise QuoteIssue("STOP", key, "NONCANONICAL_SOURCE_ROW") from error
    return nominal, checksums


def project_rows(nominal, checksums, projected, source, signal, day):
    if not isinstance(projected, dict) or projected.keys() != nominal.keys():
        stop(source, "PROJECTED_KEYS_CONFLICT")
    values = {}
    for issue, source_price in nominal.items():
        key = f"{source}/{signal}/{day}/{issue}"
        selected = projected[issue]
        if source_price is None:
            if selected is not None:
                stop(key, "UNKNOWN_SOURCE_HAS_PROJECTION")
            values[issue] = None
            continue
        if selected is None:
            raise QuoteIssue("UNKNOWN", key, "KNOWN_PRICE_PROJECTION_MISSING")
        if not isinstance(selected, dict) or selected.keys() != PROJECTION_FIELDS:
            stop(key, "INVALID_PROJECTED_PRICE")
        accepted, cents = selected["nominal_cents"], selected["cents"]
        if type(accepted) is not int or accepted != source_price:
            stop(key, "PROJECTED_NOMINAL_CONFLICT")
        if type(cents) is not int or cents <= 0:
            stop(key, "EXPECTED_POSITIVE_PROJECTED_CENTS")
        values[issue] = {"nominal_cents": source_price, "cents": cents, "row_sha256": checksums[issue]}
    return values


def quote_map(request):
    signal, day, first = request["signal"], request["date"], request["first"]
    if not valid_date(signal) or not valid_date(day) or day <= signal:
        stop("date", "INVALID_SESSION_DATE")
    if type(first) is not bool:
        stop("first", "EXPECTED_FIRST_FLAG")

    sources = {source: source_rows(request[source], source, signal, day) for source in SOURCES}
    closes, execution = sources["closes"][0], sources["execution"][0]
    if not closes:
        stop("closes", "EMPTY_CLOSES")
    if first and closes.keys() != execution.keys():
        stop("execution", "FIRST_SESSION_KEYS_CONFLICT")
    if not first and execution:
        stop("execution", "EXECUTION_OUTSIDE_FIRST_SESSION")
    common = [issue for issue in closes.keys() & execution.keys()
              if closes[issue] is not None and execution[issue] is not None]
    for issue in sorted(common):
        if closes[issue] != execution[issue]:
            stop(issue, "NOMINAL_PHASE_CONFLICT")

    projected = request["projected"]
    if not isinstance(projected, dict) or projected.keys() != set(SOURCES):
        stop("projected", "INVALID_PRICE_PHASES")
    choices = {
        source: project_rows(*sources[source], projected[source], source, signal, day)
        for source in SOURCES
    }
    for issue in sorted(common):
        close = choices["closes"][issue]
        fill = choices["execution"][issue]
        if close is not None and fill is not None and close["cents"] != fill["cents"]:
            stop(issue, "PROJECTED_PHASE_CONFLICT")

    return {"status": "OK", "mappings": {
        f"{source}/{signal}/{day}/{issue}": value
        for source in SOURCES for issue, value in choices[source].items()
    }}


def process(request) -> dict[str, Any]:
    """Проверяет номинальный слой целиком до чтения производных полей"""
    if not isinstance(request, dict) or request.get("op") != "quote_map":
        return {"status": "STOP", "reason": "EXPECTED_QUOTE_MAP_REQUEST"}
    if request.keys() - FIELDS:
        return {"status": "STOP", "reason": "UNEXPECTED_QUOTE_MAP_FIELD"}
    if FIELDS - request.keys():
        return {"status": "UNKNOWN", "reason": "QUOTE_MAP_FIELD_MISSING"}
    try:
        return quote_map(request)
    except QuoteIssue as error:
        return {"status": error.status, "key": error.key, "reason": str(error)}
