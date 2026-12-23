"""Сверка прав между учетом и полным снимком очереди Terra B"""

from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r27.results.sol_2 import window as r27


def compare(window, state, document, anchors):
    queue = document["ledger_state"]["rights"]
    opened = {(row["security_id"], row["origin"]): row for row in queue if row["status"] == "OPEN"}
    account = {row.key: row for row in state.rights}
    for sid, origin in sorted(account.keys() | opened.keys()):
        extra = dict(date=state.as_of, security_id=sid, origin=origin)
        key = sid, origin
        r27.require(key in account and key in opened, window, "rights", "open_right_missing_from_account_or_queue",
                    **extra)
        left, right = account[key], opened[key]
        r27.require((left.planned, left.amount) == (right["scheduled_date"], ledger.money(right["amount_usd"])),
                    window, "rights", "open_right_due_or_amount_mismatch", **extra)
        anchor = anchors.get((window.model, sid, origin))
        r27.require(anchor is not None, window, "rights", "unproved_open_right_terms", "UNKNOWN", **extra)
        r27.require(anchor == (right["scheduled_date"], ledger.money(right["per_share_usd"])),
                    window, "rights", "open_right_terms_mismatch", **extra)

    paid = {(row["security_id"], row["origin"]) for row in queue if row["status"] == "PAID_CONDITIONAL"}
    difference = paid.symmetric_difference(state.paid_rights)
    if difference:
        sid, origin = min(difference)
        r27.require(False, window, "rights", "paid_right_key_mismatch",
                    date=state.as_of, security_id=sid, origin=origin)


def transition(window, day, before, after, events, pretrade):
    """Сохранить прежние записи и принять новую запись только по событию этой сессии"""
    older, current = (doc["ledger_state"] for doc in (before, after))
    older_rows, current_rows = (
        {(row["security_id"], row["origin"]): row for row in state["rights"]}
        for state in (older, current)
    )
    new = {item.key: item for item in events if item.type == ledger.ENTITLEMENT}
    payments = {item.key: item for item in events if item.type == ledger.PAYMENT}
    r27.require(before["evidence_ref"] == after["evidence_ref"] and
                older["inventory_evidence_ref"] == current["inventory_evidence_ref"] and
                older["calendar_sha256"] == current["calendar_sha256"],
                window, "rights", "queue_provenance_changed", date=day)

    expected = older_rows.keys() | new.keys()
    difference = current_rows.keys() ^ expected
    if difference:
        sid, origin = min(difference)
        r27.require(False, window, "rights", "queue_right_disappeared_or_unproved",
                    date=day, security_id=sid, origin=origin)
    for key, old in older_rows.items():
        payment = payments.get(key)
        want = dict(old, status="PAID_CONDITIONAL", paid_date=payment.date) if payment else old
        r27.require(current_rows[key] == want, window, "rights", "old_queue_right_changed",
                    date=day, security_id=key[0], origin=key[1])
    for key, item in new.items():
        row, payment = current_rows[key], payments.get(key)
        actual = (row["quantity_before"], row["scheduled_date"], ledger.money(row["per_share_usd"]),
                  ledger.money(row["amount_usd"]), row["status"], row["paid_date"])
        want = (pretrade.get(item.security_id, 0), item.planned, item.per_share, item.amount,
                "PAID_CONDITIONAL" if payment else "OPEN", payment.date if payment else "")
        r27.require(actual == want, window, "rights", "new_queue_right_differs_from_pretrade_accrual",
                    date=day, security_id=key[0], origin=key[1])
