"""Чистое разнесение одной выплаты по денежным компонентам для R73"""


STATES = ("OPEN", "PAID_LOCKED", "AVAILABLE")


def process(request):
    if not isinstance(request, dict) or request.get("op") != "funds":
        return dict(status="STOP", reason="EXPECTED_FUNDS_REQUEST")
    free, right, state = (request.get(key) for key in ("free_micro", "right_micro", "state"))
    for field, value in (("free_micro", free), ("right_micro", right)):
        if value is not None and (type(value) is not int or value < 0):
            return dict(status="STOP", reason="EXPECTED_NONNEGATIVE_INTEGER", field=field)
    if state is not None and state not in STATES:
        return dict(status="STOP", reason="INVALID_AVAILABILITY_STATE")
    if free is None or right is None:
        missing = [key for key, value in (("free_micro", free), ("right_micro", right)) if value is None]
        return dict(status="UNKNOWN", reason="MISSING_MONEY_AMOUNT", fields=missing)
    if state is None:
        return dict(status="UNKNOWN", reason="MISSING_AVAILABILITY_STATE")
    return dict(status="OK", cash_micro=free + (right if state == "AVAILABLE" else 0),
                receivable_micro=right if state == "OPEN" else 0, locked_micro=right if state == "PAID_LOCKED" else 0)
