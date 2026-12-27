"""Чистая сверка результата связанной цены и начисления R75"""

from datetime import date


INPUTS = ("signal", "date", "security_id", "scheduled", "quantity", "per_share_micro")
PAIR_FIELDS = ("used", "claim_micro", "mark_cents", "planned")
RESULT_FIELDS = ("after_quantity", "earned", "prices_cents", "orders")


def iso(value):
    if not isinstance(value, str):
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def security_key(value):
    return isinstance(value, str) and bool(value.strip())


def integer(value, minimum=0):
    return type(value) is int and value >= minimum


def process(request):
    if not isinstance(request, dict) or request.get("op") != "pair_result":
        return dict(status="STOP", reason="EXPECTED_PAIR_RESULT_REQUEST")
    pair = request.get("pair")
    if pair is None:
        return dict(status="UNKNOWN", reason="MISSING_PAIRED_USE_RESPONSE")
    if not isinstance(pair, dict) or pair.get("status") != "OK":
        return dict(status="STOP", reason="PAIRED_USE_NOT_OK")
    missing = [key for key in PAIR_FIELDS if key not in pair]
    if missing:
        return dict(status="STOP", reason="INCOMPLETE_PAIRED_USE_RESPONSE", fields=missing)
    missing = [key for key in RESULT_FIELDS if request.get(key) is None]
    if missing:
        return dict(status="STOP", reason="INCOMPLETE_POST_PAIR_RESULT", fields=missing)
    missing = [key for key in INPUTS if request.get(key) is None]
    if missing:
        return dict(status="UNKNOWN", reason="MISSING_SOURCE_INPUT", fields=missing)

    signal, day, sid, planned, quantity, unit = (request[key] for key in INPUTS)
    if not all(iso(d) for d in (signal, day, planned)) or not signal < day <= planned:
        return dict(status="STOP", reason="INVALID_DATE_ORDER")
    if not security_key(sid):
        return dict(status="STOP", reason="INVALID_SECURITY_ID")
    after = request["after_quantity"]
    if not all(integer(n) for n in (quantity, unit, after)):
        return dict(status="STOP", reason="INVALID_QUANTITY_OR_AMOUNT")
    if not isinstance(request["orders"], list) or request["orders"]:
        return dict(status="STOP", reason="ORDERS_ON_PAIRED_DAY")
    if after != quantity:
        return dict(status="STOP", reason="QUANTITY_CHANGED", security_id=sid)

    earned, prices = (request[key] for key in ("earned", "prices_cents"))
    if not isinstance(prices, dict) or not all(security_key(k) and integer(v, 1) for k, v in prices.items()):
        return dict(status="STOP", reason="INVALID_CLOSING_PRICES")
    if not isinstance(earned, list):
        return dict(status="STOP", reason="EXPECTED_EARNED_LIST")
    target = []
    for row in earned:
        if (not isinstance(row, dict) or not security_key(row.get("security_id")) or row.get("origin") != day
                or not iso(row.get("planned")) or row["planned"] < day or not integer(row.get("amount_micro"))):
            return dict(status="STOP", reason="INVALID_EARNED_ROW")
        if row["security_id"] == sid:
            target.append(row)

    projected = request.get("projected_cents")
    if projected is not None and not integer(projected, 1):
        return dict(status="STOP", reason="INVALID_PROJECTED_PRICE", security_id=sid)
    if quantity == 0:
        if pair["used"] is not False or any(pair[key] is not None for key in PAIR_FIELDS[1:]):
            return dict(status="STOP", reason="PAIRED_USE_CONFLICT_FOR_ZERO_POSITION", security_id=sid)
        if target or sid in prices:
            return dict(status="STOP", reason="UNUSED_PAIR_PRESENT_IN_RESULT", security_id=sid)
        return dict(status="OK", used=False, claim_micro=0, valuation_micro=0, planned=None)

    claim = quantity * unit
    if projected is None:
        return dict(status="STOP", reason="MISSING_DECLARED_PROJECTION", security_id=sid)
    if (pair["used"] is not True or not integer(pair["claim_micro"]) or pair["claim_micro"] != claim
            or not integer(pair["mark_cents"], 1) or pair["mark_cents"] != projected or pair["planned"] != planned):
        return dict(status="STOP", reason="PAIRED_USE_CONFLICT", security_id=sid)
    if prices.get(sid) != projected:
        return dict(status="STOP", reason="PROJECTED_PRICE_MISSING_OR_CHANGED", security_id=sid)
    if len(target) != 1:
        return dict(status="STOP", reason="EXPECTED_ONE_MATCHING_ACCRUAL", security_id=sid)
    if target[0]["amount_micro"] != claim or target[0]["planned"] != planned:
        return dict(status="STOP", reason="ACCRUAL_AMOUNT_OR_TERM_CHANGED", security_id=sid)
    return dict(status="OK", used=True, claim_micro=claim, valuation_micro=quantity * projected * 10_000, planned=planned)
