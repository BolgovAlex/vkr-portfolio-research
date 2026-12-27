"""Чистый расчет суммы права на начало торговой сессии для R71"""

from datetime import date


def _iso(value):
    if not isinstance(value, str):
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _natural(value):
    return type(value) is int and value >= 0


def process(request):
    """Вернуть права в порядке входа или отказ по всему вызову"""
    if not isinstance(request, dict) or request.get("op") != "rights":
        return dict(status="STOP", reason="EXPECTED_RIGHTS_REQUEST")
    regime, origin, events = (request.get(key) for key in ("regime", "date", "events"))
    if type(regime) is not int or regime not in (0, 1, 2):
        return dict(status="STOP", reason="INVALID_REGIME")
    if not _iso(origin):
        return dict(status="STOP", reason="INVALID_ORIGIN")
    if not isinstance(events, list):
        return dict(status="STOP", reason="EXPECTED_EVENT_LIST")

    required = {"security_id", "scheduled", "quantity_before", "cash_per_share_micro"}
    seen, claims, missing = set(), [], []
    for row in events:
        if not isinstance(row, dict) or not required <= row.keys():
            return dict(status="STOP", reason="MISSING_EVENT_FIELDS")
        sid = row["security_id"]
        if not isinstance(sid, str) or not sid.strip():
            return dict(status="STOP", reason="INVALID_SECURITY_ID")
        if sid in seen:
            return dict(status="STOP", reason="DUPLICATE_SECURITY_EVENT", security_id=sid)
        seen.add(sid)

        planned = row["scheduled"]
        if not _iso(planned) or planned < origin:
            return dict(status="STOP", reason="INVALID_SCHEDULED_DATE", security_id=sid)
        quantity, unit = row["quantity_before"], row["cash_per_share_micro"]
        if not _natural(quantity):
            return dict(status="STOP", reason="INVALID_QUANTITY", security_id=sid)
        if unit is not None and not _natural(unit):
            return dict(status="STOP", reason="INVALID_CASH_PER_SHARE", security_id=sid)
        if quantity == 0:
            continue
        if unit is None:
            missing.append(sid)
        else:
            claims.append(dict(security_id=sid, origin=origin, planned=planned, amount_micro=quantity * unit))
    if missing:
        return dict(status="UNKNOWN", reason="MISSING_CASH_PER_SHARE_FOR_POSITIVE_POSITION", security_ids=missing)
    return dict(status="OK", claims=claims)
