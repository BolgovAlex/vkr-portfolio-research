"""Чистый прием уже связанной условной пары цены и права R74"""

from datetime import date
import re


HASH_FIELDS = ("event_sha256", "close_sha256", "pinned_event_sha256", "pinned_close_sha256")
INTEGER_MINIMA = {"quantity": 0, "per_share_micro": 0, "cents": 1}
REQUIRED = ("signal", "date", "security_id", "scheduled", *INTEGER_MINIMA, *HASH_FIELDS, "scenario", "execution_day")
HEX_SHA256 = re.compile(r"[0-9a-f]{64}")


def iso(day):
    if not isinstance(day, str):
        return False
    try:
        return date.fromisoformat(day).isoformat() == day
    except ValueError:
        return False


def process(request):
    if not isinstance(request, dict) or request.get("op") != "paired_use":
        return dict(status="STOP", reason="EXPECTED_PAIRED_USE_REQUEST")
    signal, day, scheduled = (request.get(key) for key in ("signal", "date", "scheduled"))
    for key, value in (("signal", signal), ("date", day), ("scheduled", scheduled)):
        if value is not None and not iso(value):
            return dict(status="STOP", reason="INVALID_DATE", field=key)
    if (signal is not None and day is not None and signal >= day) or (
            day is not None and scheduled is not None and day > scheduled):
        return dict(status="STOP", reason="PAIR_DATE_ORDER_CONFLICT")
    security = request.get("security_id")
    if security is not None and (not isinstance(security, str) or not security.strip()):
        return dict(status="STOP", reason="INVALID_SECURITY_ID")
    scenario, execution = request.get("scenario"), request.get("execution_day")
    if scenario is not None and scenario != "PLAN_CLOSE_3":
        return dict(status="STOP", reason="UNSUPPORTED_SCENARIO")
    if execution is not None and type(execution) is not bool:
        return dict(status="STOP", reason="INVALID_EXECUTION_DAY_FLAG")
    if execution:
        return dict(status="STOP", reason="PAIR_ON_EXECUTION_DAY")

    for field in HASH_FIELDS:
        digest = request.get(field)
        if digest is not None and (not isinstance(digest, str) or HEX_SHA256.fullmatch(digest) is None):
            return dict(status="STOP", reason="INVALID_SHA256", field=field)
    for part in ("event", "close"):
        actual = request.get(f"{part}_sha256")
        pinned = request.get(f"pinned_{part}_sha256")
        if actual is not None and pinned is not None and actual != pinned:
            return dict(status="STOP", reason="SOURCE_FINGERPRINT_MISMATCH", side=part)
    for field, minimum in INTEGER_MINIMA.items():
        number = request.get(field)
        if number is not None and (type(number) is not int or number < minimum):
            return dict(status="STOP", reason="INVALID_INTEGER", field=field)

    missing = [field for field in REQUIRED if request.get(field) is None]
    if missing:
        return dict(status="UNKNOWN", reason="MISSING_PAIRED_INPUT", fields=missing)
    quantity = request["quantity"]
    if quantity == 0:
        return dict(status="OK", used=False, claim_micro=None, mark_cents=None, planned=None)
    return dict(status="OK", used=True, claim_micro=quantity * request["per_share_micro"],
                mark_cents=request["cents"], planned=scheduled)
