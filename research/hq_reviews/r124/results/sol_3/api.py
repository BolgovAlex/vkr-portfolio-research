"""Датированная очередь условий выбытия R124"""

from datetime import date
from fractions import Fraction


COMMON_FIELDS = ("day", "ticker", "event_id", "kind", "state", "successor")
CLAIM_FIELDS = ("cash_claim", "whole_claim", "fraction_claim", "special_claim")
DELTA_FIELDS = ("free_cash_delta", "successor_available_delta")
UNKNOWN = "UNKNOWN"


def iso_day(value, label):
    try:
        if date.fromisoformat(value).isoformat() == value:
            return value
    except (TypeError, ValueError):
        pass
    raise ValueError(f"{label}: INVALID_ISO_DATE {value!r}")


def fraction_field(text, label):
    if text == UNKNOWN:
        return None
    if isinstance(text, str):
        try:
            return Fraction(text)
        except (ValueError, ZeroDivisionError) as error:
            raise ValueError(f"{label}: INVALID_FRACTION {text!r}") from error
    raise ValueError(f"{label}: INVALID_FRACTION {text!r}")


def _check_roster(history, asof):
    if not isinstance(history, dict):
        raise ValueError("roster_history: EXPECTED_DATE_MAP")
    for day, members in history.items():
        iso_day(day, "roster_history")
        if day > asof:
            raise ValueError(f"roster_history: FUTURE_DAY {day}")
        if not isinstance(members, (set, frozenset)) or any(
            not isinstance(ticker, str) or not ticker for ticker in members
        ):
            raise ValueError(f"roster_history: INVALID_TICKER_SET {day}")


def _validate_event(row, asof):
    if not isinstance(row, dict) or any(
        field not in row or not isinstance(row[field], str) for field in COMMON_FIELDS
    ):
        raise ValueError("events: INVALID_REQUIRED_FIELDS")
    ticker, event_id, kind, when = row["ticker"], row["event_id"], row["kind"], row["day"]
    label = f"events {ticker}/{when}"
    iso_day(when, label)
    if when > asof:
        raise ValueError(f"{label}: FUTURE_DAY")
    if not ticker or not event_id or not row["state"] or kind not in ("CONVERSION", "VENUE"):
        raise ValueError(f"{label}: INVALID_EVENT_HEADER")
    if kind == "CONVERSION":
        for field in (*CLAIM_FIELDS, *DELTA_FIELDS):
            value = fraction_field(row.get(field), f"{label}/{field}")
            if field not in CLAIM_FIELDS or value is None:
                continue
            if value < 0:
                raise ValueError(f"{label}/{field}: NEGATIVE_CLAIM")
            if field == "whole_claim" and value.denominator != 1:
                raise ValueError(f"{label}/{field}: EXPECTED_WHOLE_SHARES")
            if field == "fraction_claim" and value >= 1:
                raise ValueError(f"{label}/{field}: EXPECTED_FRACTIONAL_REMAINDER")
    return ticker, event_id, kind, when


def _latest_events(events, asof):
    if not isinstance(events, list):
        raise ValueError("events: EXPECTED_LIST")
    latest = {}
    seen = set()
    identities = {}
    for row in events:
        ticker, event_id, kind, when = _validate_event(row, asof)
        event_key = (ticker, when)
        if event_key in seen:
            raise ValueError(f"events: DUPLICATE_TICKER_DAY {event_key}")
        if identities.setdefault(event_id, (ticker, kind)) != (ticker, kind):
            raise ValueError(f"events: CONFLICTING_EVENT_ID {event_id}")
        seen.add(event_key)
        if ticker not in latest or when > latest[ticker]["day"]:
            latest[ticker] = row
    return latest


def _roster_link(ticker, closed_days, history):
    next_day = None
    for day in reversed(closed_days):
        if ticker in history[day]:
            return day, next_day
        next_day = day
    return None, None


def transitions(asof, roster_history, events):
    """Возвращает последнее состояние и связь с точной архивной меткой"""
    iso_day(asof, "asof")
    _check_roster(roster_history, asof)
    latest = _latest_events(events, asof)
    closed_days = sorted(roster_history)
    result = {}
    for ticker, row in sorted(latest.items()):
        last_seen, exit_day = _roster_link(ticker, closed_days, roster_history)
        result[ticker] = dict(last_seen=last_seen, exit_day=exit_day, event=dict(row))
    return result
