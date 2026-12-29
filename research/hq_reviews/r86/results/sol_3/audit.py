"""Разбор проекций событий и проверка предшествующего дивиденда R86."""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation


KEY = ("year", "signal", "date", "security_id", "kind")
MONEY_UNKNOWN = "unresolved_cash_amount_or_payment"
PAYMENT_OUTSIDE = "payment_outside_development"
BASIS_UNKNOWN = "unresolved_basis_distribution_or_multiple_actions"
UNKNOWN = "UNKNOWN"
OUTSIDE = "OUTSIDE"


class InvalidInput(ValueError):
    def __init__(self, key, reason):
        super().__init__(f"{key} {reason}")
        self.issue = {"key": key, "reason": reason}


def event_key(row, kind_field="kind"):
    return (*(row[field] for field in KEY[:-1]), row[kind_field])


def require(condition, key, reason):
    if not condition:
        raise InvalidInput("/".join(key) if isinstance(key, tuple) else key, reason)


def iso(value, key):
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise InvalidInput(key, "INVALID_DATE") from None
    if parsed.isoformat() != value:
        raise InvalidInput(key, "INVALID_DATE")
    return parsed


def positive_rate(value, key):
    require(isinstance(value, str), key, "INVALID_RATE")
    if value == "":
        return None
    try:
        amount = Decimal(value)
    except InvalidOperation:
        raise InvalidInput(key, "INVALID_RATE") from None
    require(amount.is_finite() and amount >= 0, key, "INVALID_RATE")
    return amount if amount > 0 else None


@dataclass(frozen=True, slots=True)
class DividendTerms:
    origin: str
    rate: Decimal
    payment_scope: str
    scheduled: str
    lag: int | None


def model_terms(row):
    if (row["kind"], row["status"]) != ("dividends", "CONDITIONAL"):
        return None
    key = "/".join(event_key(row))
    rate = positive_rate(row["cash_usd"], key)
    if rate is None:
        return None
    origin = iso(row["date"], key)
    require(row["year"] == str(origin.year), key, "EVENT_OUTSIDE_START")
    planned = row["scheduled"]
    if planned == OUTSIDE:
        return DividendTerms(row["date"], rate, OUTSIDE, "", None)
    if not planned:
        return DividendTerms(row["date"], rate, UNKNOWN, "", None)
    pay = iso(planned, key)
    require(origin <= pay, key, "PAYMENT_BEFORE_EVENT")
    if pay.year != origin.year:
        return DividendTerms(row["date"], rate, OUTSIDE, "", None)
    return DividendTerms(row["date"], rate, "IN_WINDOW", planned, (pay - origin).days)


def _payment_proxy(target, lag):
    if lag is None:
        return UNKNOWN, ""
    day = iso(target["date"], "/".join(event_key(target)))
    planned = day + timedelta(days=lag)
    if planned.year != day.year:
        return OUTSIDE, ""
    return "IN_WINDOW", planned.isoformat()


def prior_estimate(target, history):
    """Брать ближайшее предыдущее подтвержденное событие своего старта и кода."""
    if target["kind"] != "dividends":
        return _prior_fields(reason="NOT_APPLICABLE_SPLIT")
    related = [row for row in history if row["year"] == target["year"]
               and row["security_id"] == target["security_id"] and row["date"] < target["date"]]
    terms = [term for row in related if (term := model_terms(row)) is not None]
    if not terms:
        return _prior_fields(reason="NO_PRIOR_CONDITIONAL_DIVIDEND")

    previous = max(terms, key=lambda term: term.origin)
    split = max((row["date"] for row in related if row["kind"] == "splits"
                 and row["status"] != "CONDITIONAL" and row["date"] >= previous.origin), default="")
    if split:
        return _prior_fields(previous, split=split, reason="INTERVENING_UNRESOLVED_SPLIT")

    scope, projected = _payment_proxy(target, previous.lag)
    return _prior_fields(previous, reason="PRIOR_CONDITIONAL_EVENT", comparable=True,
                         scope=scope, projected=projected)


def _prior_fields(prior=None, *, split="", reason, comparable=False, scope=UNKNOWN, projected=""):
    return {
        "prior_date": prior.origin if prior else "",
        "prior_rate_usd": prior.rate if prior else None,
        "prior_lag_days": prior.lag if prior else None,
        "prior_payment_scope": prior.payment_scope if prior else UNKNOWN,
        "prior_reason": reason, "prior_unresolved_split_date": split,
        "proxy_rate_usd": prior.rate if comparable else None,
        "proxy_lag_days": prior.lag if comparable else None,
        "proxy_payment_scope": scope, "proxy_payment_date": projected,
    }


def _error_fields(actual, estimate, unit):
    delta = estimate - actual if actual is not None and estimate is not None else None
    return {
        f"{unit}_error": delta,
        f"{unit}_abs_error": abs(delta) if delta is not None else None,
        f"{unit}_exact": int(delta == 0) if delta is not None else None,
    }


def mask_event(target, history):
    """Оценка на одной маске с контрольной ставкой и календарным лагом."""
    actual = model_terms(target)
    if actual is None:
        return None
    masked_target = dict(zip(KEY, event_key(target), strict=True))
    estimate = prior_estimate(masked_target, history)
    if not estimate["prior_date"]:
        relation = "NO_HISTORY"
    elif estimate["prior_date"][:7] == target["date"][:7]:
        relation = "SAME_MONTH"
    else:
        relation = "DIFFERENT_MONTH"
    return {
        **masked_target,
        "rate_usd": actual.rate, "source_payment_scope": actual.payment_scope,
        "scheduled": actual.scheduled, "lag_days": actual.lag,
        **estimate, "month_relation": relation, "target_month": target["date"][:7],
        **_error_fields(actual.rate, estimate["proxy_rate_usd"], "rate_usd"),
        **_error_fields(actual.lag, estimate["proxy_lag_days"], "lag_days"),
    }


def explain_gap(source, original, history):
    """Различить причину исходной остановки и применимость ориентира."""
    key = event_key(source)
    require(key == event_key(original), key, "RECOVERY_SOURCE_KEY_MISMATCH")
    require(original["status"] == "STOP" and source["result"] == UNKNOWN,
            key, "GAP_STATUS_MISMATCH")
    require(source["scheduled"] == "", key, "UNEXPECTED_RECOVERED_PAYMENT_DATE")
    require(all(source[flag] in ("0", "1") for flag in ("cash_failure", "basis_failure")),
            key, "INVALID_RECOVERY_FLAGS")
    kind, status = source["kind"], source["source_status"]
    rate = None
    if (kind, status) == ("splits", BASIS_UNKNOWN):
        require(source["basis_failure"] == "1", key, "MISSING_BASIS_FAILURE")
        cause, rate_status, payment_scope = "UNRESOLVED_SPLIT_BASIS", "NOT_APPLICABLE", "NOT_APPLICABLE"
    elif (kind, status) == ("dividends", PAYMENT_OUTSIDE):
        require(source["cash_failure"] == "1", key, "MISSING_CASH_FAILURE")
        if source["basis_failure"] == "0":
            rate = positive_rate(source["rate_usd"], "/".join(key))
        cause = "PAYMENT_OUTSIDE_WINDOW"
        rate_status = "KNOWN_CONDITIONAL_RATE" if rate is not None else UNKNOWN
        payment_scope = OUTSIDE
    elif (kind, status) == ("dividends", MONEY_UNKNOWN):
        require(source["cash_failure"] == "1", key, "MISSING_CASH_FAILURE")
        cause, rate_status, payment_scope = "UNCONFIRMED_RATE_OR_PAYMENT", UNKNOWN, UNKNOWN
    else:
        raise InvalidInput("/".join(key), "UNEXPLAINED_RECOVERY_STATUS")
    masked_target = dict(zip(KEY, key, strict=True))
    estimate = prior_estimate(masked_target, history)
    return {
        **masked_target,
        "source_status": status, "rate_usd": rate,
        "prior_date": estimate["prior_date"], "prior_rate_usd": estimate["prior_rate_usd"],
        "focus": int(source["focus"]), "initial_status": original["status"],
        "recovery_status": source["result"], "cause": cause, "source_rate_status": rate_status,
        "source_payment_scope": payment_scope, "source_payment_date": "",
        "cash_failure": int(source["cash_failure"]), "basis_failure": int(source["basis_failure"]),
        **{k: v for k, v in estimate.items() if k not in ("prior_date", "prior_rate_usd")},
        "actual_position": UNKNOWN, "actual_payment_date": UNKNOWN, "actual_cash_availability": UNKNOWN,
    }


def priority_example(row):
    assert row["focus"] == 1
    source_rate, proxy_rate = row["rate_usd"], row["proxy_rate_usd"]
    amount = source_rate * 100 if source_rate is not None else None
    proxy_amount = proxy_rate * 100 if proxy_rate is not None else None
    return {
        **{name: row[name] for name in KEY},
        "test_shares": 100, "source_status": row["source_status"], "source_rate_usd": source_rate,
        "source_conditional_right_usd": amount, "source_payment_scope": row["source_payment_scope"],
        "source_in_window_receipt": "OUTSIDE_MODEL_WINDOW" if row["source_payment_scope"] == OUTSIDE else UNKNOWN,
        "prior_date": row["prior_date"], "proxy_rate_usd": proxy_rate, "proxy_right_usd": proxy_amount,
        "proxy_lag_days": row["proxy_lag_days"], "proxy_payment_scope": row["proxy_payment_scope"],
        "proxy_payment_date": row["proxy_payment_date"], "proxy_reason": row["prior_reason"],
        "actual_position": UNKNOWN, "actual_receipt_usd": UNKNOWN, "actual_cash_availability": UNKNOWN,
    }
