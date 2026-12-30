"""Состояние точной архивной метки в одной месячной паре R125"""

from datetime import date


UNKNOWN = "UNKNOWN"
END_STATES = ("SEEN", "NO_CLOSE", "OUTSIDE")


def _day(value, label):
    try:
        if date.fromisoformat(value).isoformat() == value:
            return value
    except (TypeError, ValueError):
        pass
    raise ValueError(f"{label}: INVALID_ISO_DATE")


def _index_rows(rows):
    by_ticker = {}
    bounds = None
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("rows: INVALID_STRUCTURE")
        ticker = row.get("ticker")
        if not isinstance(ticker, str) or not ticker:
            raise ValueError("rows: INVALID_TICKER")
        label = f"rows {ticker}"
        start = _day(row.get("start"), label)
        end = _day(row.get("end"), label)
        if start >= end or (bounds is not None and bounds != (start, end)):
            raise ValueError(f"{label}: DIFFERING_OR_INVALID_PAIR_DATES")
        bounds = start, end
        if ticker in by_ticker:
            raise ValueError(f"{label}: DUPLICATE_TICKER")
        if type(row.get("crossing")) is not bool or row.get("end_status") not in END_STATES:
            raise ValueError(f"{label}: INVALID_MASK_OR_END_STATUS")
        by_ticker[ticker] = row
    return bounds, by_ticker


def _index_latest(events, bounds, by_ticker):
    latest = {}
    seen = set()
    for event in events:
        if not isinstance(event, dict):
            raise ValueError("events: INVALID_STRUCTURE")
        ticker = event.get("ticker")
        if not isinstance(ticker, str) or ticker not in by_ticker:
            raise ValueError("events: EVENT_WITHOUT_START_ROW")
        label = f"events {ticker}"
        when = _day(event.get("day"), label)
        if not bounds[0] <= when <= bounds[1]:
            raise ValueError(f"{label}: EVENT_OUTSIDE_PAIR")
        if any(not isinstance(event.get(field), str) or not event[field]
               for field in ("state", "event_id")):
            raise ValueError(f"{label}: INVALID_EVENT_HEADER")
        key = (ticker, when)
        if key in seen:
            raise ValueError(f"{label}: DUPLICATE_EVENT_DAY {when}")
        seen.add(key)
        if ticker not in latest or when > latest[ticker]["day"]:
            latest[ticker] = event
    return latest


def resolve(rows, events):
    """Показывает последнее видимое состояние события и факт выхода"""
    if not isinstance(rows, list) or not isinstance(events, list):
        raise ValueError("pair: EXPECTED_ROWS_AND_EVENTS_LISTS")
    bounds, by_ticker = _index_rows(rows)
    latest = _index_latest(events, bounds, by_ticker)
    result = {}
    for ticker, row in sorted(by_ticker.items()):
        event = latest.get(ticker)
        if row["crossing"] != (event is not None):
            raise ValueError(f"rows {ticker}: CROSSING_MASK_CONFLICT")
        left = row["end_status"] == "OUTSIDE"
        if event is not None or left:
            result[ticker] = dict(
                left_index=left, event=dict(event) if event is not None else None,
                state=event["state"] if event is not None else UNKNOWN,
            )
    return result
