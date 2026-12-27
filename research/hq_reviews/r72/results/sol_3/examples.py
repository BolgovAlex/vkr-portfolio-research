"""Вымышленные ключи для проверок совместности и причинности"""

from adapter import process
from audit import PRICE_FIELDS, qualify
from coverage import bp


SCOPE = "SYNTHETIC_ONLY"


def fixture():
    keys = dict(signal="2020-03-02", date="2020-03-06", security_id="SYN.EXAMPLE")
    event = dict(keys, event_type="dividends", cash_failure="True", basis_failure="False", usability="STOP")
    proposal = dict(keys, scenario="PLAN_CLOSE_3", scheduled="2020-03-12")
    close = dict(keys, phase="close", status="UNKNOWN", **dict.fromkeys(PRICE_FIELDS, ""))
    candidate = dict(keys, phase="conditional_close", status="SCENARIO_ONLY", **dict.fromkeys(PRICE_FIELDS, "9500"))
    return keys, event, proposal, close, candidate


def examples():
    keys, event, proposal, close, candidate = fixture()
    day = keys["date"]
    request = dict(keys, op="event_map", base_status="UNKNOWN", event=event, proposal=proposal)
    sample = dict(scope=SCOPE, request=request, response=process(request))
    incompatible_close = dict(close, **dict.fromkeys(PRICE_FIELDS, "9500"))
    existing_close = dict(incompatible_close, status="OK")
    cases = (
        ("COMPLETE_PAIR", close, event, proposal, candidate, day),
        ("CHANGED_EVENT_DATE", close, dict(event, date="2020-03-05"), proposal, candidate, day),
        ("CHANGED_PROPOSAL_DATE", close, event, dict(proposal, date="2020-03-05"), candidate, day),
        ("UNPAIRED_PRICE", close, event, None, candidate, day),
        ("UNPAIRED_RIGHT", close, event, proposal, None, day),
        ("UNKNOWN_FILLED_IN_PLACE", incompatible_close, event, proposal, candidate, day),
        ("UNKNOWN_OVERWRITTEN_STATUS", existing_close, event, proposal, candidate, day),
        ("PREMATURE_CLOSE", close, event, proposal, candidate, "2020-03-05"),
        ("NO_PROPOSAL_NO_PRICE", close, event, None, None, day),
    )
    audit = []
    for label, base, action, offer, separate, through in cases:
        result = qualify(base, action, offer, separate, through)
        audit.append(dict(scope=SCOPE, test=label, through=through, close_date=base["date"],
                          presented_status=base["status"], result_status=result["status"], reason=result.get("reason"),
                          returned_base_status=result.get("base_status"), candidate=result.get("candidate")))
    first, last = 10_000, 9_500
    movements = [dict(scope=SCOPE, first_cents=first, last_cents=last, cash_per_share_cents=cash,
                      price_change_bp=bp(first, last), total_return_bp=bp(first, last + cash) if cash is not None else None,
                      total_return_status="UNKNOWN" if cash is None else "SYNTHETIC_ONLY")
                 for cash in (None, 200)]
    return sample, audit, movements
