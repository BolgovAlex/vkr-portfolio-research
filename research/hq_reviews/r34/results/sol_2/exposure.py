"""Изолированная зависимость от цены и новой ставки DTE на 13.03."""

from functools import lru_cache

from research.hq_reviews.r30.results.sol_2.pinned import decode
from research.hq_reviews.r31.results.sol_2.source import pack

from . import inputs


DTE = "CUSIP.233331107"
DAY = "2020-03-13"
EVENT = "dividends"


@lru_cache(maxsize=1)
def _case():
    key = dict(signal=inputs.SIGNAL, date=DAY, security_id=DTE)
    price = inputs.one(inputs.rows(inputs.HQ / "r25/results/terra_a/closes.csv"), **key)["admissible"]
    block = inputs.one(inputs.rows(inputs.HQ / "r33/inputs/blocks.csv"), **key, event_type=EVENT)
    day = inputs.one(inputs.rows(inputs.R34 / "march.csv"), signal=inputs.SIGNAL, date=DAY)
    initial = inputs.rows(inputs.R34 / "exits.csv")
    schedule = inputs.rows(inputs.HQ / "r29/inputs/slots.csv")
    books = {}
    for model, number in zip(inputs.MODELS, ("7", "8", "9"), strict=True):
        exit_row = inputs.one(initial, signal=inputs.SIGNAL, security_id=DTE, symbol="DTE", model=model)
        slot = inputs.one(schedule, path="nominal", signal=inputs.SIGNAL, model=model, slot=number)
        shares = int(exit_row["shares"])
        if shares <= 0 or slot["authorization"] != "NOT_GRANTED" or exit_row["authorization"] != "NOT_GRANTED":
            raise ValueError("unverified_initial_dte_position")
        books[model] = (slot, shares)
    if (price != "UNKNOWN" or day["events"] != "1" or day["authorization"] != "NOT_GRANTED"
            or (block["source"], block["amount_available"], block["admitted_on_date"],
                block["blocked_on_date"], block["account_advanced"], block["authorization"])
            != ("STOP", "UNKNOWN", "0", "1", "0", "NOT_GRANTED")):
        raise ValueError("dte_source_status_mismatch")
    return books, price, block, day["source_sha256"]


def _provider_check(slot, source_day, source_sha256, expected, provider):
    if source_day is None:
        return "UNKNOWN", "missing_source_document"
    if (not isinstance(source_day, bytes) or source_sha256 != expected
            or inputs.digest(source_day) != expected):
        return "STOP", "source_day_pin_mismatch"
    doc = decode(source_day)
    row, = doc["events"]
    if ((doc["signal"], doc["date"]) != (inputs.SIGNAL, DAY)
            or (row["signal"], row["date"], row["security_id"], row["event_type"], row["usability"])
            != (inputs.SIGNAL, DAY, DTE, EVENT, "STOP")):
        return "STOP", "source_event_mismatch"

    try:
        answer = provider(dict(slot), DAY, source_day, source_sha256)
    except Exception:
        return "STOP", "provider_refused"
    if not isinstance(answer, dict) or set(answer) != {"terms", "blocked"}:
        return "STOP", "invalid_provider_response"
    if answer["blocked"] not in ([(DTE, EVENT)], [[DTE, EVENT]]):
        return "STOP", "provider_blocked_keys_mismatch"
    if not isinstance(answer["terms"], bytes) or answer["terms"] != pack(inputs.SIGNAL, DAY, []):
        return "STOP", "provider_terms_mismatch"
    return "PASS", ""


def assess(model, sold, source_day, source_sha256, provider):
    """Вернуть коэффициенты при цене и новой ставке. Счета и прежние права не передаются."""
    if model not in inputs.MODELS:
        raise ValueError("invalid_model")
    books, price, block, expected = _case()
    slot, initial = books[model]
    if sold is not None and (type(sold) is not int or not 0 <= sold <= initial):
        raise ValueError("invalid_sale_quantity")
    provider_status, provider_reason = _provider_check(slot, source_day, source_sha256, expected, provider)
    remaining = "UNKNOWN" if sold is None else initial - sold
    dependency = "ZERO_COEFFICIENT" if remaining == 0 else "UNKNOWN"
    return dict(
        model=model, slot=slot["slot"], signal=inputs.SIGNAL, date=DAY, security_id=DTE, symbol="DTE",
        initial_shares=initial, sold_shares="UNKNOWN" if sold is None else sold, remaining_shares=remaining,
        price_coefficient=remaining, rate_coefficient=remaining, price_dependency=dependency,
        new_right_dependency=dependency, dte_valuation="INDEPENDENT_AT_ZERO" if remaining == 0 else "UNKNOWN",
        price_admissible=price, event_source_status=block["source"],
        rate_availability=block["amount_available"], source_pin_sha256=expected,
        provider_status=provider_status, provider_reason=provider_reason,
        live_status="STOP", live_reason="unproved_due_payment", last_close=inputs.SIGNAL,
        authorization=slot["authorization"], account_advanced=0,
    )
