"""Проверка отдельной кандидатной котировки в номинальной базе"""

from datetime import date
from decimal import Decimal, InvalidOperation
import re


NOMINAL_BASIS = "NOMINAL_HISTORICAL_SHARE"
SYNTHETIC_ID = re.compile(r"SYNTHETIC\.[A-Z0-9][A-Z0-9._-]*")


class EvidenceIssue(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(f"{key}: {reason}")
        self.status = status
        self.key = key
        self.reason = reason


def require(condition, key, reason):
    if not condition:
        raise EvidenceIssue("STOP", key, reason)


def iso(value, key):
    if not isinstance(value, str):
        raise EvidenceIssue("STOP", key, "INVALID_DATE")
    try:
        normalized = date.fromisoformat(value).isoformat()
    except ValueError as error:
        raise EvidenceIssue("STOP", key, "INVALID_DATE") from error
    require(normalized == value, key, "INVALID_DATE")
    return normalized


def decimal_value(raw, key):
    if not isinstance(raw, str) or not raw.strip():
        raise EvidenceIssue("UNKNOWN", key, "SOURCE_VALUE_MISSING")
    try:
        value = Decimal(raw)
    except InvalidOperation as error:
        raise EvidenceIssue("STOP", key, "INVALID_DECIMAL") from error
    require(value.is_finite(), key, "NONFINITE_VALUE")
    return value


def cents(raw, key):
    value = decimal_value(raw, key)
    require(value > 0, key, "NONPOSITIVE_CLOSE_PRICE")
    numerator, denominator = value.as_integer_ratio()
    result, remainder = divmod(numerator * 100, denominator)
    require(remainder == 0, key, "CLOSE_NOT_IN_INTEGER_CENTS")
    return result


def confirmed_source(row, key):
    ref = row.get("source_ref")
    if not isinstance(ref, str) or not ref.strip():
        raise EvidenceIssue("UNKNOWN", key, "SOURCE_REFERENCE_MISSING")


def evidence_row(value, issue, session, key):
    if value is None:
        raise EvidenceIssue("UNKNOWN", key, "EVIDENCE_MISSING")
    if not isinstance(value, dict):
        raise EvidenceIssue("STOP", key, "EXPECTED_EVIDENCE_OBJECT")
    require(value.get("security_id") == issue and value.get("date") == session,
            key, "EVIDENCE_KEY_CONFLICT")
    confirmed_source(value, key)
    return value


def proof_value(row, field, key):
    value = row.get(field)
    if value in (None, "", "UNKNOWN"):
        raise EvidenceIssue("UNKNOWN", f"{key}/{field}", "CONFIRMATION_MISSING")
    return value


def flag(row, field, key):
    value = row.get(field)
    if value in (None, "", "UNKNOWN"):
        raise EvidenceIssue("UNKNOWN", f"{key}/{field}", "SOURCE_FLAG_MISSING")
    require(value in ("false", "true"), f"{key}/{field}", "INVALID_SOURCE_FLAG")
    return value == "true"


def validate_quote(evidence, issue, session, key):
    quote = evidence_row(evidence.get("quote"), issue, session, key)
    require(proof_value(quote, "field", key) == "Close", key, "QUOTE_FIELD_NOT_CLOSE")
    require(proof_value(quote, "currency", key) == "USD", key, "QUOTE_UNIT_NOT_USD")
    require(proof_value(quote, "basis", key) == NOMINAL_BASIS, key, "QUOTE_BASIS_NOT_NOMINAL")
    require(decimal_value(quote.get("share_factor"), f"{key}/share_factor") == 1,
            key, "QUOTE_SHARE_FACTOR_NOT_ONE")
    return quote, cents(quote.get("value_usd"), f"{key}/value_usd")


def validate_cash_event(raw, issue, session, key):
    event = evidence_row(raw, issue, session, key)
    require(proof_value(event, "event_type", key) == "dividends", key, "CASH_EVENT_NOT_DIVIDEND")
    require(proof_value(event, "currency", key) == "USD", key, "CASH_EVENT_UNIT_NOT_USD")
    require(proof_value(event, "basis", key) == NOMINAL_BASIS, key, "CASH_EVENT_BASIS_NOT_NOMINAL")
    amount = decimal_value(event.get("amount_per_share_usd"), f"{key}/amount_per_share_usd")
    due = iso(proof_value(event, "scheduled_date", key), f"{key}/scheduled_date")
    require(amount >= 0 and due >= session, key, "CASH_EVENT_AMOUNT_OR_DATE_CONFLICT")


def validate_basis_event(raw, issue, session, key):
    event = evidence_row(raw, issue, session, key)
    require(proof_value(event, "basis", key) == NOMINAL_BASIS, key, "BASIS_EVENT_NOT_NOMINAL")
    require(decimal_value(event.get("share_factor"), f"{key}/share_factor") == 1,
            key, "BASIS_EVENT_FACTOR_NOT_ONE")


def market_pending(original, evidence, key):
    """Фиксирует условия для реального ключа, даже если предложено подтверждение"""
    tries_synthetic = evidence.get("scope") == "SYNTHETIC_ONLY"
    reasons = [
        ("admission", "MARKET_KEY_CANNOT_BE_SYNTHETIC" if tries_synthetic else "MARKET_PRICE_NOT_GRANTED"),
        ("quote", "CONFIRM_CLOSE_USD_PER_NOMINAL_HISTORICAL_SHARE"),
    ]
    if original.get("source_rows") != "1" or not original.get("source_close_usd"):
        reasons.append(("original", "ORIGINAL_CLOSE_OR_UNIQUE_ROW_NOT_CONFIRMED"))
    if original.get("unit") != "USD":
        reasons.append(("quote/currency", "USD_DENOMINATION_NOT_CONFIRMED"))
    if original.get("cash_failure") == "true":
        reasons.extend((
            ("cash_event/amount_per_share_usd", "CONFIRM_DIVIDEND_PER_HISTORICAL_SHARE"),
            ("cash_event", "RECONCILE_CASH_EVENT_BEFORE_CLEARING_PRICE_FLAG"),
        ))
    if (original.get("basis_failure") == "true" or original.get("source_status") == "unresolved_price_basis"):
        reasons.append(("basis_event", "CONFIRM_HISTORICAL_SHARE_BASIS"))
    return {
        "status": "STOP" if tries_synthetic else "UNKNOWN",
        "issues": [{"key": f"{key}/{part}", "reason": reason} for part, reason in reasons],
    }


def synthetic_candidate(original, evidence, issue, session, key):
    require(evidence.get("scope") == "SYNTHETIC_ONLY", key, "SYNTHETIC_SCOPE_REQUIRED")
    source_rows = original.get("source_rows")
    if source_rows in (None, "", "0") or not original.get("source_close_usd"):
        raise EvidenceIssue("UNKNOWN", f"{key}/original", "ORIGINAL_CLOSE_MISSING")
    require(source_rows == "1", f"{key}/original", "ORIGINAL_CLOSE_NOT_UNIQUE")
    require(original.get("unit") == "USD", f"{key}/original", "ORIGINAL_UNIT_NOT_USD")
    require(original.get("source_status") in ("conditional_nominal_vendor_close", "unresolved_price_basis"),
            f"{key}/original", "ORIGINAL_CLOSE_CLASS_UNSUPPORTED")
    source_price = cents(original.get("source_close_usd"), f"{key}/original/source_close_usd")
    quote, candidate_price = validate_quote(evidence, issue, session, f"{key}/quote")
    changed = candidate_price != source_price
    cash_issue = flag(original, "cash_failure", f"{key}/original")
    basis_flag = flag(original, "basis_failure", f"{key}/original")
    old_factor = decimal_value(original.get("share_factor_from_anchor"), f"{key}/original/share_factor_from_anchor")
    require(old_factor > 0, f"{key}/original", "INVALID_ORIGINAL_SHARE_FACTOR")
    basis_issue = basis_flag or old_factor != 1 or original.get("source_status") == "unresolved_price_basis"
    cash = evidence.get("cash_event")
    basis = evidence.get("basis_event")
    if cash_issue:
        require(not changed or cash is not None, f"{key}/cash_event", "PRICE_CHANGE_WITHOUT_CASH_EVENT")
        validate_cash_event(cash, issue, session, f"{key}/cash_event")
    if basis_issue:
        require(not changed or basis is not None, f"{key}/basis_event", "PRICE_CHANGE_WITHOUT_BASIS_EVENT")
        validate_basis_event(basis, issue, session, f"{key}/basis_event")
    if changed:
        revision = quote.get("revision_ref")
        require(isinstance(revision, str) and bool(revision.strip()), f"{key}/quote/revision_ref",
                "PRICE_REVISION_NOT_CONFIRMED")

    dollars, change = divmod(candidate_price, 100)
    nominal = f"{dollars}.{change:02d}"
    return {
        "status": "OK", "scope": "SYNTHETIC_ONLY",
        "candidate": {
            **original,
            "source_status": "conditional_nominal_vendor_close",
            "source_close_usd": nominal, "admissible_close_usd": nominal,
            "share_factor_from_anchor": "1.0", "cash_failure": "false", "basis_failure": "false",
            "unit_evidence": "nominal_close_candidate_usd", "admissible": "OK", "reason": "",
        },
    }


def process(request):
    """Проверяет доказательство и возвращает отдельный результат"""
    try:
        require(isinstance(request, dict) and request.get("op") == "close", "op", "EXPECTED_CLOSE")
        session = iso(request.get("date"), "date")
        issue = request.get("security_id")
        if not isinstance(issue, str) or not issue.strip() or "/" in issue:
            raise EvidenceIssue("STOP", "security_id", "INVALID_SECURITY_ID")
        original, evidence = request.get("original"), request.get("evidence")
        if not isinstance(original, dict) or not isinstance(evidence, dict):
            raise EvidenceIssue("STOP", f"{session}/{issue}", "EXPECTED_ORIGINAL_AND_EVIDENCE_OBJECTS")
        signal = iso(original.get("signal"), "original/signal")
        key = f"{signal}/{session}/{issue}"
        require(signal < session and original.get("security_id") == issue and original.get("date") == session,
                key, "ORIGINAL_KEY_CONFLICT")
        if SYNTHETIC_ID.fullmatch(issue) is None:
            return market_pending(original, evidence, key)
        return synthetic_candidate(original, evidence, issue, session, key)
    except EvidenceIssue as error:
        return {"status": error.status, "issues": [{"key": error.key, "reason": error.reason}]}
