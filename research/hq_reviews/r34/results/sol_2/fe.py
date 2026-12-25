"""Проверка права FE перед первой сессией марта без перехода счета."""

from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger

from . import inputs


FE = "CUSIP.337932107"
NEXT = "2020-03-02"


def inspect_due(state, queue, calendar):
    """Сверить старое право Sol 2 и очередь Terra B. Подтверждение платежа не создается."""
    next_session = calendar.next_open(state.as_of)
    if (state.as_of, next_session) != (inputs.SIGNAL, NEXT):
        raise ValueError("invalid_first_march_session")
    between = [row for row in state.rights if state.as_of < row.planned < next_session]
    if len(between) != 1 or between[0].security_id != FE or between[0].planned in calendar.sessions:
        raise ValueError("unexpected_off_session_right")
    right, = between
    ref = inputs.one(queue["ledger_state"]["rights"], model=state.model, security_id=FE, origin=right.origin)
    overdue = [row for row in queue["ledger_state"]["rights"]
               if row["status"] == "OPEN" and row["scheduled_date"] < next_session]
    if ((queue["asof"], queue["model"], queue["queue_complete"]) != (state.as_of, state.model, True)
            or overdue != [ref] or ref["scheduled_date"] != right.planned or ref["paid_date"]
            or ledger.money(ref["amount_usd"]) != right.amount
            or (ref["actual_credit"], ref["cash_available"]) != ("UNKNOWN", "UNKNOWN")):
        raise ValueError("fe_queue_mismatch")
    return dict(
        model=state.model, last_close=state.as_of, next_session=next_session, security_id=FE, symbol="FE",
        origin=right.origin, planned_date=right.planned, planned_session=0,
        right_usd=ledger.text(right.amount), queue_right_status=ref["status"],
        required_input="off_session_payments", required_type=ledger.PAYMENT, evidence_status="MISSING",
        ledger_status="UNKNOWN", ledger_reason="unproved_due_payment",
        terra_b_status="STOP", terra_b_reason="overdue_open_right", live_status="STOP",
        actual_credit=ref["actual_credit"], cash_available=ref["cash_available"], account_advanced=0,
    )
