"""Датированные состояния событий и индексные выходы R126"""

from collections import defaultdict
from datetime import date
from fractions import Fraction


UNKNOWN = "UNKNOWN"
EVENT_KEYS = ("event_id", "ticker", "day", "kind", "state")
CLAIMS = ("cash_claim", "whole_claim", "fraction_claim", "special_claim")


def _day(value, label):
    try:
        if date.fromisoformat(value).isoformat() == value:
            return value
    except (TypeError, ValueError):
        pass
    raise ValueError(f"{label}: INVALID_ISO_DATE")


def _frame_day(frame, label):
    if not isinstance(frame, dict):
        raise ValueError(f"{label}: INVALID_FRAME")
    return _day(frame.get("day"), label)


def _members(frame):
    members = set()
    rows = frame.get("base")
    when = frame["day"]
    if not isinstance(rows, list):
        raise ValueError(f"base {when}: EXPECTED_LIST")
    for row in rows:
        ticker = row.get("ticker") if isinstance(row, dict) else None
        if not isinstance(ticker, str) or not ticker or row.get("day") != when:
            raise ValueError(f"base {when}: INVALID_ROW")
        if ticker in members:
            raise ValueError(f"base {when}: DUPLICATE_TICKER {ticker}")
        members.add(ticker)
    return members


def _funds(frame):
    by_ticker, by_id = defaultdict(list), defaultdict(list)
    rows = frame.get("funds")
    when = frame["day"]
    if not isinstance(rows, list):
        raise ValueError(f"funds {when}: EXPECTED_LIST")
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError(f"funds {when}: INVALID_ROW")
        ticker, cusip = row.get("ticker"), row.get("security_id")
        if not all(isinstance(value, str) and value for value in (ticker, cusip)):
            raise ValueError(f"funds {when}: INVALID_KEY")
        by_ticker[ticker].append(cusip)
        by_id[cusip].append(ticker)
    return by_ticker, by_id


def _fund_candidate(ticker, funds):
    by_ticker, by_id = funds
    ids = by_ticker.get(ticker, ())
    if not ids:
        return None, "NO_EXACT_TICKER"
    if len(ids) != 1:
        return None, "AMBIGUOUS_TICKER"
    cusip = ids[0]
    if len(by_id[cusip]) != 1:
        return None, "AMBIGUOUS_CUSIP"
    return cusip, "EXACT"


def _fund_status(ticker, previous, current):
    previous_cusip, previous_match = _fund_candidate(ticker, previous)
    _, current_match = _fund_candidate(ticker, current)
    kept = UNKNOWN
    if previous_cusip is not None:
        named = current[1].get(previous_cusip, ())
        if not named:
            kept = "ABSENT_FROM_FUND_FRAME"
        elif len(named) == 1 and _fund_candidate(named[0], current)[0] == previous_cusip:
            kept = "SAME_CUSIP_SAME_TICKER" if named[0] == ticker else "SAME_CUSIP_OTHER_TICKER"
    return dict(fund_previous_match=previous_match, fund_current_match=current_match, fund_status=kept)


def _validate_event(row):
    if not isinstance(row, dict) or any(
        not isinstance(row.get(key), str) or not row[key] for key in EVENT_KEYS
    ):
        raise ValueError("events: INVALID_HEADER")
    _day(row["day"], f"events {row['ticker']}")
    if row["kind"] not in ("CONVERSION", "VENUE"):
        raise ValueError(f"events {row['ticker']}: INVALID_KIND")
    return row


def rights_status(event):
    if event is None or event["kind"] != "CONVERSION" or event["state"] == "PENDING":
        return UNKNOWN
    known = 0
    for field in CLAIMS:
        value = event.get(field)
        if value in (None, UNKNOWN):
            continue
        if not isinstance(value, str):
            raise ValueError(f"events {event['ticker']}/{event['day']}: INVALID_CLAIM")
        try:
            if Fraction(value) < 0:
                raise ValueError
        except (ValueError, ZeroDivisionError):
            raise ValueError(f"events {event['ticker']}/{event['day']}: INVALID_CLAIM") from None
        known += 1
    if known == 0:
        return UNKNOWN
    return "KNOWN" if known == len(CLAIMS) else "PARTIAL"


def _apply_phases(state, events, start, end):
    if not isinstance(state, dict) or not isinstance(events, list):
        raise ValueError("events: EXPECTED_STATE_MAP_AND_EVENT_LIST")
    updated = {}
    for key, raw in state.items():
        row = _validate_event(raw)
        if key != row["event_id"] or row["day"] > start:
            raise ValueError(f"state {row['ticker']}: INVALID_LEFT_STATE")
        updated[key] = dict(row)

    pending = []
    seen = set()
    for raw in events:
        row = _validate_event(raw)
        key, when = row["event_id"], row["day"]
        label = f"events {row['ticker']}/{when}"
        if not start <= when <= end:
            raise ValueError(f"{label}: OUTSIDE_FRAME")
        if (key, when) in seen:
            raise ValueError(f"{label}: DUPLICATE_PHASE")
        seen.add((key, when))
        if when == start:
            if updated.get(key) != row:
                raise ValueError(f"{label}: LEFT_EDGE_STATE_CONFLICT")
            continue
        pending.append(row)

    phases = []
    for row in sorted(pending, key=lambda item: (item["day"], item["ticker"], item["event_id"])):
        key = row["event_id"]
        old = updated.get(key)
        if old is not None and (old["ticker"], old["kind"]) != (row["ticker"], row["kind"]):
            raise ValueError(f"events {row['ticker']}/{row['day']}: EVENT_ID_CONFLICT")
        updated[key] = dict(row)
        phases.append(dict(row))
    return updated, phases


def _event_for_exit(rows, start):
    if not rows:
        return dict(event_id=None, phase_day=None, phase_kind=None, phase_state=None,
                    status=UNKNOWN, reason="NO_DATED_EVENT", rights_status=UNKNOWN)
    latest_day = max(row["day"] for row in rows)
    events = [row for row in rows if row["day"] == latest_day]
    if len(events) != 1:
        return dict(event_id=None, phase_day=latest_day, phase_kind=None, phase_state=None,
                    status=UNKNOWN, reason="AMBIGUOUS_LATEST_EVENTS", rights_status=UNKNOWN)
    event = events[0]
    base = dict(phase_day=latest_day, phase_kind=event["kind"], phase_state=event["state"])
    if latest_day < start:
        return dict(base, event_id=None, status=UNKNOWN, reason="OLDER_EVENT_LINK_UNKNOWN",
                    rights_status=UNKNOWN)
    reason = "VENUE_ONLY" if event["kind"] == "VENUE" else "DATED_CONVERSION_PHASE"
    return dict(base, event_id=event["event_id"], status=event["state"], reason=reason,
                rights_status=rights_status(event))


def advance(previous, current, state):
    """Переносит снапшот состояний и возвращает все фазы прошедшего месяца"""
    start, end = _frame_day(previous, "previous"), _frame_day(current, "current")
    prev, now = date.fromisoformat(start), date.fromisoformat(end)
    if 12 * (now.year - prev.year) + now.month - prev.month != 1:
        raise ValueError(f"frames {start}/{end}: EXPECTED_ADJACENT_MONTHS")
    departed = _members(previous) - _members(current)
    updated, phases = _apply_phases(state, current.get("events"), start, end)
    old_funds, new_funds = _funds(previous), _funds(current)
    events = defaultdict(list)
    for row in updated.values():
        events[row["ticker"]].append(row)
    exits = {
        ticker: dict(
            **_event_for_exit(events[ticker], start),
            **_fund_status(ticker, old_funds, new_funds),
            trading_end_status=UNKNOWN,
            availability_status=UNKNOWN,
        )
        for ticker in sorted(departed)
    }
    return dict(state=updated, phases=phases, exits=exits)
