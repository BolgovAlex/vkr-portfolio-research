"""Чистая проверка условного полного исполнения одного вымышленного объема"""

CENT_MICRO = 10_000
RATES = (3, 10)
FIELDS = frozenset(("op", "bp", "sent", "limit_cents", "price_cents"))


def process(request):
    """Проверяет ценовой лимит для уже допустимой по ресурсам заявки"""
    if not isinstance(request, dict) or request.get("op") != "fill":
        return {"status": "STOP", "reason": "EXPECTED_FILL_REQUEST"}
    if request.keys() - FIELDS:
        return {"status": "STOP", "reason": "UNEXPECTED_FILL_FIELD"}
    bp, sent, limit, price = (request.get(name) for name in ("bp", "sent", "limit_cents", "price_cents"))
    if any(value is None for value in (bp, sent, limit, price)):
        return {"status": "UNKNOWN", "reason": "FILL_INPUT_MISSING"}
    if type(bp) is not int or bp not in RATES:
        return {"status": "STOP", "reason": "INVALID_FEE_BP"}
    if type(sent) is not int:
        return {"status": "STOP", "reason": "EXPECTED_SIGNED_INTEGER_QUANTITY"}
    if type(limit) is not int or type(price) is not int or min(limit, price) <= 0:
        return {"status": "STOP", "reason": "EXPECTED_POSITIVE_INTEGER_CENTS"}

    accepted = (sent > 0 and price <= limit) or (sent < 0 and price >= limit)
    filled = sent if accepted else 0
    nominal = abs(filled) * price
    return {"status": "OK", "filled": filled, "fee_micro": nominal * bp, "gross_micro": nominal * CENT_MICRO}
