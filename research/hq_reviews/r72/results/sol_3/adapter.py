"""Чистая сверка ключей события и отдельного предложения R72"""

from datetime import date


KEY = ("signal", "date", "security_id")
FIELDS = {*KEY, "op", "base_status", "event", "proposal"}


def iso(value):
    if not isinstance(value, str):
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def process(request):
    if not isinstance(request, dict) or request.get("op") != "event_map" or not FIELDS <= request.keys():
        return dict(status="STOP", reason="EXPECTED_EVENT_MAP_FIELDS")
    signal, day, sid = (request[key] for key in KEY)
    if not iso(signal) or not iso(day) or day < signal or not isinstance(sid, str) or not sid.strip():
        return dict(status="STOP", reason="INVALID_EVENT_MAP_KEY")
    base = request["base_status"]
    if base not in ("OK", "UNKNOWN"):
        return dict(status="STOP", reason="INVALID_BASE_STATUS")

    event, proposal = (request[name] for name in ("event", "proposal"))
    for label, row in (("EVENT", event), ("PROPOSAL", proposal)):
        if row is None:
            continue
        if not isinstance(row, dict) or tuple(row.get(k) for k in KEY) != (signal, day, sid):
            return dict(status="STOP", reason=f"{label}_KEY_MISMATCH")
        for field, value in row.items():
            if not isinstance(value, str):
                return dict(status="STOP", reason=f"{label}_FIELD_NOT_STRING", field=field)
    if proposal is not None:
        if base != "UNKNOWN":
            return dict(status="STOP", reason="PROPOSAL_REQUIRES_UNKNOWN_BASE")
        if event is None:
            return dict(status="STOP", reason="PROPOSAL_WITHOUT_EVENT")
        if event.get("event_type") != "dividends" or event.get("cash_failure") != "True":
            return dict(status="STOP", reason="PROPOSAL_REQUIRES_CASH_FAILURE")
        if proposal.get("scenario") != "PLAN_CLOSE_3":
            return dict(status="STOP", reason="UNSUPPORTED_PROPOSAL_SCENARIO")
        planned = proposal.get("scheduled")
        if not iso(planned) or planned < day:
            return dict(status="STOP", reason="INVALID_PROPOSAL_SCHEDULE")
    return dict(status="OK", base_status=base, candidate=proposal is not None)
