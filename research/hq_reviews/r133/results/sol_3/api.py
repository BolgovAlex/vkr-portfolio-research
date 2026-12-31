"""Локальный календарь денежных требований прежнего держателя"""

from collections import defaultdict
from datetime import date
from fractions import Fraction
from functools import cache

from r129.results.sol_3.api import SessionCalendar
from r131.results.sol_3.api import evaluate


UNKNOWN = "UNKNOWN"
END = "2021-12-31"
OUTSIDE = "AFTER_WINDOW"
PUBLIC_FIELDS = ("positive", "missing", "elapsed", "pending", "unknown", "shared", "unresolved")
SUPPORTED = {
    "cash_amount_and_payable_supported",
    "primary_cash_and_cta_supported_price_basis",
    "payment_outside_development",
}


@cache
def _sessions():
    from r133 import feed

    return SessionCalendar(feed.sessions(feed.END))


def _amount(raw):
    if raw is None or raw == "" or type(raw) is bool:
        return None
    try:
        out = Fraction(str(raw))
    except (ValueError, ZeroDivisionError, OverflowError):
        return None
    return out if out >= 0 else None


def _term(row, field):
    if row.get(f"{field}_outside") or row.get("event_status") == "payment_outside_development":
        return OUTSIDE
    value = row.get(field)
    if value in (None, "", UNKNOWN):
        return None
    try:
        valid = date.fromisoformat(value).isoformat() == value and row["day"] <= value <= END
    except (TypeError, ValueError):
        valid = False
    if not valid:
        raise ValueError("CLAIMS_INVALID_DOCUMENT_DATE")
    return value


def _signature(row):
    return (row.get("source_symbol"), row.get("event_status"), _amount(row.get("cash_usd")),
            _amount(row.get("split_ratio")), _term(row, "payable_on"),
            row.get("basis_failure"), row.get("cash_failure"))


def _agreement(values):
    agreed = {value for value in values if value is not None}
    return (next(iter(agreed)) if len(agreed) == 1 else None), len(agreed) > 1


def _documented_terms(rows, old, end, joint):
    """Читает условия уже признанной записи без подмены ее календаря R131"""
    anchors = (old, end) if joint else (old,)
    base = {r["signal_date"]: r for r in rows if r["source"] == "base"
            and r["event_type"] == "dividends" and r["signal_date"] in anchors}
    edits = {r["signal_date"]: r for r in rows if r["source"] == "correction"
             and r["event_type"] == "dividends" and r["signal_date"] in anchors}
    source = base.get(old, {}).get("source_symbol")
    if not isinstance(source, str) or not source or source == UNKNOWN:
        return None, None, "UNPROVED_OLD_EVENT_LINK"
    if len(base) > 1 and _signature(base[end]) != _signature(base[old]):
        return None, None, "ANCHOR_EVENT_CONFLICT"
    if any(anchor not in base or r.get("source_symbol") != source for anchor, r in edits.items()):
        return None, None, "UNPROVED_CORRECTION_LINK"
    overlay = next((r for r in rows if r["source"] == "overlay"), None)
    if overlay is not None and overlay.get("symbol") != source:
        return None, None, "OVERLAY_SYMBOL_MISMATCH"

    def field(name, read, overlay_name):
        revised = [read(r, name) for r in edits.values() if r.get("event_status") in SUPPORTED]
        original = [read(r, name) for r in base.values() if r.get("event_status") in SUPPORTED]
        admitted = revised if any(v is not None for v in revised) else original
        if overlay is not None:
            admitted.append(read(overlay, overlay_name))
        return _agreement(admitted)

    rate, bad_rate = field("cash_usd", lambda row, key: _amount(row.get(key)), "amount_usd")
    term, bad_term = field("payable_on", _term, "pay_date")
    issue = "CONFLICTING_DOCUMENT_TERMS" if bad_rate or bad_term else None
    return rate, term, issue


def _entry_metadata(job, signal, frame, following, right_day):
    """Индексирует только разрешенную фазу общей сессии"""
    actions = defaultdict(list)
    for row in frame["actions"]:
        sid = row.get("security_id")
        if sid and frame["start"] < row["day"] <= frame["day"]:
            actions[sid, row["day"]].append(row)
    nominal = defaultdict(list)
    if following is not None:
        for row in following["actions"]:
            if row["day"] == right_day and (sid := row.get("security_id")):
                actions[sid, right_day].append(row)
        for row in following["nominal"]:
            if row["date"] == right_day and row["anchor"] in (job["day"], job["end"]):
                nominal[row["security_id"]].append(row)
    tickers = {member["cusip"]: ticker for ticker, member in signal["members"].items()
               if member["cusip"] is not None}
    return actions, nominal, tickers


def _stable_units(job, sid, frame, shared_rows, actions, observed, shared_day):
    if any(observed[k] for k in ("unit_unknown_paths", "session_gap_paths", "incompatible_entry_paths")):
        return False
    rows = (r for r in (*frame["nominal"], *shared_rows) if r["security_id"] == sid
            and r["anchor"] == job["day"] and r["kind"] == "path" and r["date"] <= shared_day)
    if any(r.get("basis_failure") is not False or _amount(r.get("factor")) != 1 for r in rows):
        return False
    return not any(
        row["source"] == "distribution" or row.get("event_type") == "splits"
        for (security, _), entries in actions.items() if security == sid for row in entries
    )


def _calendar_row(ticker, sid, d, amount, term, first, plan, on_shared, amount_reason, term_reason):
    return dict(
        ticker=ticker, security_id=sid, right_day=d,
        amount_usd=str(amount) if amount is not None else None,
        amount_reason=amount_reason if amount is None else None,
        payable_on=term if term != OUTSIDE else None, first_planned_session=first,
        term_reason=("TERM_OUTSIDE_WINDOW" if term == OUTSIDE else term_reason),
        plan_status=plan, plan_status_at_shared_close=on_shared,
        received_usd=None, receipt_status=UNKNOWN,
        spendable_usd=None, spendable_status=UNKNOWN, cash_reason="NO_CONFIRMED_RECEIPT",
    )


def _by_close(job, records, decision, sessions, actions, tickers, shared_day):
    known = []
    for record in sorted(records, key=lambda r: (r.day, r.security_id)):
        sid = record.security_id
        _, term, issue = _documented_terms(actions[sid, record.day], job["day"], job["end"], False)
        first = sessions.days[record.first_index] if record.first_index is not None else None
        if record.after_window:
            term = OUTSIDE
        elif term == OUTSIDE or sessions.openings(term)[0] != first:
            term = None
        if term is None:
            term_reason = "CONDITION_DATE_UNKNOWN" if first else "TERM_UNKNOWN"
        else:
            term_reason = "PAYMENT_SESSION_UNKNOWN" if first is None else None
        on_shared = record.status(decision + 1, 0).upper() if shared_day is not None else UNKNOWN
        known.append(_calendar_row(
            tickers[sid], sid, record.day, record.amount, term, first, record.status(decision, 0).upper(),
            on_shared, issue or "AMOUNT_OR_UNIT_UNKNOWN", term_reason,
        ))
    return known


def _on_shared(job, signal, quantities, frame, following, sessions, actions, nominal, tickers, expected):
    if following is None:
        return None
    if not expected:
        return []
    old, end, d = job["day"], job["end"], following["span"][1]
    target = []
    zero = dict.fromkeys(quantities, 0)
    for (sid, day), evidence in sorted(actions.items()):
        ticker = tickers.get(sid)
        quantity = quantities.get(ticker)
        if day != d or quantity is None or quantity <= 0 or not any(
            r["source"] == "overlay" or r.get("event_type") == "dividends" for r in evidence
        ):
            continue
        single = zero | {ticker: quantity}
        counts, observed, _, _ = evaluate(job, signal, single, frame, following, sessions)
        if not counts["shared"]:
            continue
        if counts["shared"] != 1:
            raise ValueError("CLAIMS_UNEXPECTED_SHARED_MULTIPLICITY")
        joint = any(r["anchor"] == end and r["kind"] == "entry" for r in nominal[sid])
        rate, term, issue = _documented_terms(evidence, old, end, joint)
        unit = _stable_units(job, sid, frame, nominal[sid], actions, observed, d)
        amount = rate * quantity if rate is not None and unit else None
        first = sessions.openings(term)[0] if term not in (None, OUTSIDE) else None
        plan = ("PENDING" if term == OUTSIDE or first is not None and first > d else
                "ELAPSED" if first is not None else UNKNOWN)
        amount_reason = issue or ("AMOUNT_UNKNOWN" if rate is None else "SHARED_UNIT_OR_ORDER_UNKNOWN")
        term_reason = ("TERM_UNKNOWN" if term is None else
                       "PAYMENT_SESSION_UNKNOWN" if term != OUTSIDE and first is None else None)
        target.append(_calendar_row(
            ticker, sid, d, amount, term, first, plan, plan, amount_reason, term_reason,
        ))
    if len(target) != expected:
        raise ValueError("CLAIMS_SHARED_COUNT_MISMATCH")
    return target


def _claims(job, signal, size, frame, following, sessions):
    if not isinstance(size, dict) or not isinstance(size.get("quantities"), dict):
        raise ValueError("CLAIMS_INVALID_SIZE")
    sizes = size["quantities"]
    counts, observed, records, decision = evaluate(job, signal, sizes, frame, following, sessions)
    day = following["span"][1] if following is not None else None
    actions, nominal, tickers = _entry_metadata(job, signal, frame, following, day)
    private = dict(
        signal_day=job["day"], month_close=job["end"], shared_session=day,
        shared_reason="RIGHT_CENSORED" if day is None else None,
        rights_to_close=_by_close(job, records, decision, sessions, actions, tickers, day),
        shared_rights=_on_shared(job, signal, sizes, frame, following, sessions,
                                 actions, nominal, tickers, counts["shared"]),
        missing_quantities=[
            dict(ticker=ticker, quantity=None, reason="ENTRY_UNIT_OR_PRICE_UNKNOWN")
            for ticker, quantity in sizes.items() if quantity is None
        ],
        diagnostics=observed, receipt_status=UNKNOWN, spendable_status=UNKNOWN,
    )
    public = {key: counts[key] for key in PUBLIC_FIELDS}
    if day is None:
        public["shared"] = None
    return dict(public=public, private=private)


def claims(job, signal, size, frame, following):
    """Сводка и локальная детализация для команды даты с последующей оценкой"""
    return _claims(job, signal, size, frame, following, _sessions())
