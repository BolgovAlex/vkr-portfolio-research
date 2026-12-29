"""Проверка условий дивиденда на одном ключе US_CLOSE_PAIR_87."""

from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from decimal import Decimal, InvalidOperation
from fractions import Fraction


KEY = ("year", "signal", "date", "security_id")
MATCH = "MATCH"
CONFLICT = "CONFLICT"
UNKNOWN = "UNKNOWN"
OUTSIDE = "OUTSIDE"
ABSOLUTE_TOLERANCE = Fraction("0.00051")
RELATIVE_TOLERANCE = Fraction("0.0005")


class InvalidInput(ValueError):
    def __init__(self, key, reason):
        super().__init__(f"{key} {reason}")
        self.issue = {"key": key, "reason": reason}


def row_key(row):
    return tuple(row[name] for name in KEY)


def require(condition, key, reason):
    if not condition:
        raise InvalidInput("/".join(key) if isinstance(key, tuple) else key, reason)


def iso(value, key):
    try:
        result = date.fromisoformat(value)
    except (ValueError, TypeError):
        raise InvalidInput(key, "INVALID_DATE") from None
    require(result.isoformat() == value, key, "INVALID_DATE")
    return result


def numeric(value, key):
    if value == "":
        return None
    require(isinstance(value, str), key, "INVALID_NUMERIC_FIELD")
    try:
        decimal = Decimal(value)
    except InvalidOperation:
        raise InvalidInput(key, "INVALID_NUMERIC_FIELD") from None
    require(decimal.is_finite(), key, "INVALID_NUMERIC_FIELD")
    return Fraction(decimal)


def _count(value, key):
    if value == "":
        return None
    require(isinstance(value, str) and value.isascii() and value.isdecimal(),
            key, "INVALID_COUNT")
    return int(value)


def status_of(value, good):
    if value is None or value == "":
        return UNKNOWN
    return MATCH if value == good else CONFLICT


def tolerance(reference):
    return max(ABSOLUTE_TOLERANCE, RELATIVE_TOLERANCE * reference)


@dataclass(frozen=True, slots=True)
class Interval:
    state: str
    lower: Fraction | None = None
    upper: Fraction | None = None
    lower_included: bool | None = None

    def contains(self, scale):
        if self.state == UNKNOWN or scale is None:
            return None
        if scale <= 0 or self.state == "EMPTY":
            return False
        return self.state == "ALL_POSITIVE" or self.lower <= scale <= self.upper


def compatible_scale(provider, reference):
    """Точное решение денежного неравенства по положительному масштабу."""
    if provider is None or reference is None or provider < 0 or reference < 0:
        return Interval(UNKNOWN)
    cap = tolerance(reference)
    if provider == 0:
        return Interval("ALL_POSITIVE", Fraction(0), None, False) if reference <= cap else Interval("EMPTY")
    lower = max(Fraction(0), (reference - cap) / provider)
    upper = (reference + cap) / provider
    return Interval("BOUNDED", lower, upper, lower > 0)


@dataclass(frozen=True, slots=True)
class Payment:
    scope: str
    date: str = ""
    lag: int | None = None
    reason: str = ""


def payment_term(value, origin):
    if value == "":
        return Payment(UNKNOWN, reason="PAYMENT_DATE_ABSENT")
    if value == OUTSIDE:
        return Payment(OUTSIDE, reason="DATE_OUTSIDE_WINDOW")
    try:
        day = iso(value, "payment_date")
    except InvalidInput:
        return Payment(CONFLICT, reason="PAYMENT_DATE_INVALID")
    if day < origin:
        visible = value if day.year == origin.year else ""
        return Payment(CONFLICT, visible, reason="PAYMENT_BEFORE_EVENT")
    if day.year != origin.year:
        return Payment(OUTSIDE, reason="DATE_OUTSIDE_WINDOW")
    return Payment("IN_WINDOW", value, (day - origin).days, "KNOWN_CALENDAR_DATE")


def _link_check(event, link, signal, unique_symbol):
    if not unique_symbol:
        return CONFLICT, "DUPLICATE_SYMBOL_ON_DATE"
    if link["status"] != "SIGNAL_ONLY":
        return UNKNOWN, "SIGNAL_LINK_NOT_ADMITTED"
    if not event["symbol"] or not link["symbol"] or not link["v1_security_id"]:
        return UNKNOWN, "LINK_IDENTIFIER_MISSING"
    if event["symbol"] != link["symbol"]:
        return CONFLICT, "EVENT_AND_SIGNAL_SYMBOL_DIFFER"
    try:
        anchor = datetime.fromisoformat(link["anchor_utc"])
    except (TypeError, ValueError):
        return UNKNOWN, "ANCHOR_TIME_UNVERIFIED"
    if anchor.tzinfo is None or anchor.utcoffset() is None:
        return UNKNOWN, "ANCHOR_TIME_UNVERIFIED"
    decision = datetime.combine(signal, time(23), tzinfo=timezone.utc)
    if anchor > decision:
        return CONFLICT, "ANCHOR_AFTER_SIGNAL_CUTOFF"
    return MATCH, "SIGNAL_ONLY"


def _amount_status(amount):
    if amount is None:
        return UNKNOWN
    return MATCH if amount >= 0 else CONFLICT


def _choose_reference(terms_n, primary, independent):
    if terms_n == 1 and primary is not None:
        return primary, "PRIMARY_TERMS"
    if terms_n in (0, 1) and independent is not None:
        return independent, "INDEPENDENT_RATE"
    return None, UNKNOWN


def _choose_payment(terms_n, primary, provider, primary_present):
    if terms_n == 1 and primary_present:
        return primary, "PRIMARY_TERMS"
    if terms_n in (0, 1):
        return (provider, "PROVIDER_PAY") if provider.scope != UNKNOWN else (provider, UNKNOWN)
    return Payment(UNKNOWN, reason="PRIMARY_TERMS_COUNT_UNRESOLVED"), UNKNOWN


def _money_comparison(provider, reference, scale, shared_gate, scale_gate):
    raw_delta = provider - reference if shared_gate and provider is not None and reference is not None else None
    scaled = provider * scale if shared_gate and scale_gate and provider is not None else None
    scaled_delta = scaled - reference if scaled is not None and reference is not None else None
    cap = tolerance(reference) if reference is not None and reference >= 0 else None
    interval = compatible_scale(provider, reference) if shared_gate else Interval(UNKNOWN)
    raw_status = UNKNOWN if raw_delta is None else (MATCH if abs(raw_delta) <= cap else CONFLICT)
    scale_check = UNKNOWN if scaled_delta is None else (MATCH if abs(scaled_delta) <= cap else CONFLICT)
    if scaled_delta is not None:
        assert interval.contains(scale) == (scale_check == MATCH)
    return scaled, raw_delta, scaled_delta, cap, raw_status, scale_check, interval


def analyze_event(event, link, close_r86, *, unique_symbol=True):
    """Сверить проекции без восстановления отсутствующих условий."""
    key = row_key(event)
    require(row_key(link) == row_key(close_r86) == key, key, "KEY_MISMATCH")
    key_text = "/".join(key)
    origin, signal = iso(event["date"], key_text), iso(event["signal"], key_text)
    require(event["year"] == str(origin.year) and signal < origin,
            key, "EVENT_OUTSIDE_SIGNAL_WINDOW")
    event_n = _count(event["event_n"], key_text)
    terms_n = _count(event["terms_n"], key_text)
    primary = numeric(event["primary_amount"], key_text)
    independent = numeric(event["independent_amount"], key_text)
    provider = numeric(event["provider_amount"], key_text)
    require(terms_n != 0 or (primary is None and not event["primary_pay"]),
            key, "PRIMARY_FIELDS_WITHOUT_ROW")
    reference, reference_source = _choose_reference(terms_n, primary, independent)
    provider_due = payment_term(event["provider_pay"], origin)
    primary_due = payment_term(event["primary_pay"], origin)
    payment, payment_source = _choose_payment(terms_n, primary_due, provider_due, bool(event["primary_pay"]))

    scale = numeric(link["scale"], key_text)
    factor = numeric(close_r86["factor"], key_text)
    link_check, link_reason = _link_check(event, link, signal, unique_symbol)
    if link_check != MATCH or event_n != 1:
        reference, reference_source = None, UNKNOWN
        payment = Payment(UNKNOWN, reason="EVENT_LINK_OR_COUNT_UNRESOLVED")
        payment_source = UNKNOWN
    for name in ("basis_failure", "cash_failure"):
        require(close_r86[name] in ("", "0", "1"), key, "INVALID_CLOSE_FLAG")
    require(event["has_source_hash"] in ("", "0", "1"), key, "INVALID_SOURCE_HASH_FLAG")
    checks = {
        "signal_link_check": link_check,
        "event_count_check": status_of(event_n, 1),
        "primary_ambiguity_check": UNKNOWN if terms_n is None else
        (MATCH if terms_n in (0, 1) else CONFLICT),
        "currency_check": status_of(event["currency"], "USD"),
        "source_tier_check": MATCH if event["tier"] else UNKNOWN,
        "source_hash_check": status_of(event["has_source_hash"], "1"),
        "quantity_factor_check": status_of(factor, Fraction(1)),
        "prior_basis_flag_check": status_of(close_r86["basis_failure"], "0"),
        "provider_amount_check": _amount_status(provider),
        "reference_amount_check": _amount_status(reference),
    }
    scale_value_check = UNKNOWN if scale is None else (MATCH if scale > 0 else CONFLICT)
    shared_gate = (all(value == MATCH for name, value in checks.items() if name != "reference_amount_check")
                   and checks["reference_amount_check"] != CONFLICT)
    (scaled, raw_delta, delta, cap, raw_check, scale_check, interval) = _money_comparison(
        provider, reference, scale, shared_gate, scale_value_check == MATCH
    )

    checks["scale_value_check"] = scale_value_check
    blockers = [name for name, value in checks.items() if value == CONFLICT]
    if scale_check == CONFLICT:
        blockers.append("SCALED_AMOUNT_CONFLICT")
    if payment.scope == OUTSIDE:
        blockers.append("PAYMENT_OUTSIDE_WINDOW")
    elif payment.scope == CONFLICT:
        blockers.append(payment.reason)
    unresolved = [name for name, value in checks.items() if value == UNKNOWN]
    if payment.scope == UNKNOWN:
        unresolved.append(payment.reason)
    unresolved.append("SESSION_CUSIP_CLASS_UNVERIFIED")

    return {
        **dict(zip(KEY, key, strict=True)),
        "provider_scaled_usd": scaled, "reference_usd": reference,
        "scale_check": scale_check, "payment_scope": payment.scope,
        "symbol": event["symbol"], "provider_unscaled_usd": provider,
        "primary_amount_usd": primary, "independent_amount_usd": independent,
        "reference_source": reference_source,
        "reference_inputs_difference_usd": primary - independent
        if primary is not None and independent is not None else None,
        "scale": scale, "scale_as_projected": link["scale"], "quantity_factor": factor,
        "tolerance_usd": cap, "unscaled_minus_reference_usd": raw_delta,
        "scaled_minus_reference_usd": delta, "unscaled_check": raw_check,
        "provider_pay_scope": provider_due.scope, "provider_pay_date": provider_due.date,
        "provider_lag_days": provider_due.lag,
        "primary_pay_scope": primary_due.scope, "primary_pay_date": primary_due.date,
        "primary_lag_days": primary_due.lag,
        "payment_source": payment_source, "payment_date": payment.date,
        "payment_lag_days": payment.lag, "payment_reason": payment.reason,
        "signal_link_status": link["status"], "signal_link_reason": link_reason,
        "v1_security_id": link["v1_security_id"], "anchor_utc": link["anchor_utc"],
        "currency": event["currency"], "event_n": event_n, "terms_n": terms_n,
        "primary_terms_presence": {0: "ABSENT", 1: "UNIQUE", None: UNKNOWN}.get(terms_n, "AMBIGUOUS"),
        "reference_tier": event["tier"], "has_source_hash": event["has_source_hash"],
        "r86_close_basis_failure": close_r86["basis_failure"], "r86_close_cash_failure": close_r86["cash_failure"],
        **checks, "event_date_identity": UNKNOWN,
        "projection_status": "STOP" if blockers else UNKNOWN,
        "observed_blockers": "|".join(blockers), "unknown_checks": "|".join(unresolved),
        "full_s04_cause": UNKNOWN, "actual_payment_date": UNKNOWN, "actual_cash_availability": UNKNOWN,
        "interval": interval,
    }
