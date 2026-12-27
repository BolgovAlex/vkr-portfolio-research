"""Дневной срез зарегистрированных событий из переданных строк R83."""

from collections import Counter
from datetime import date


YEARS = ("2019", "2021")
KEY_FIELDS = ("year", "signal", "date", "security_id", "ordinal", "event_rows")
EVENT_FIELDS = (
    "year", "signal", "date", "security_id", "trading", "kind", "rows", "status", "cash_usd", "ratio", "scheduled",
)
SCHEDULE_FIELDS = ("year", "signal", "next_session", "end", "slot", "replaced")


class SliceError(ValueError):
    def __init__(self, key, reason):
        super().__init__(f"{key} {reason}")
        self.issue = {"key": key, "reason": reason}


def require(ok, key, reason):
    if not ok:
        raise SliceError(key, reason)


def iso(value, key):
    try:
        same = date.fromisoformat(value).isoformat() == value
    except (ValueError, TypeError):
        same = False
    require(same, key, "INVALID_DATE")
    return value


def code(value):
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def record(value, fields, key):
    require(isinstance(value, dict) and value.keys() == set(fields)
            and all(isinstance(item, str) for item in value.values()), key, "INVALID_ROW_SHAPE")


def count(value, key, minimum=0):
    require(value.isascii() and value.isdigit(), key, "INVALID_COUNT")
    try:
        number = int(value)
    except ValueError:
        raise SliceError(key, "INVALID_COUNT") from None
    require(number >= minimum, key, "INVALID_COUNT")
    return number


def scope(query):
    require(isinstance(query, dict), "query", "EXPECTED_OBJECT")
    year, signal, day = (query.get(name) for name in ("year", "signal", "date"))
    require(year in YEARS, "year", "UNKNOWN_START")
    iso(signal, "signal")
    iso(day, "date")
    key = f"{year}/{signal}/{day}"
    schedule = query.get("schedule")
    record(schedule, SCHEDULE_FIELDS, f"{key}/schedule")
    require((schedule["year"], schedule["signal"]) == (year, signal), key, "SCHEDULE_KEY_MISMATCH")
    start = f"{int(year)-1}-12-31"
    first = iso(schedule["next_session"], f"{key}/next_session")
    end = iso(schedule["end"], f"{key}/end")
    slot = count(schedule["slot"], f"{key}/slot", 1)
    require(start <= signal < first <= day <= end <= f"{year}-12-31"
            and day[:4] == first[:4] == end[:4] == year and 1 <= slot <= 12
            and (signal == start) == (slot == 1) and schedule["replaced"] in ("0", "1"),
            key, "DATE_OUTSIDE_WINDOW")
    active = query.get("active")
    require(isinstance(active, list) and len(active) == 16 and all(code(sid) for sid in active)
            and len(set(active)) == 16, key, "INVALID_ACTIVE")
    return (year, signal, day), key, active


def select_rows(rows, dated_key, key, active):
    require(isinstance(rows, list) and bool(rows), key, "MISSING_DAILY_ROWS")
    coverage = {}
    ordinals = {}
    for row in rows:
        record(row, KEY_FIELDS, f"{key}/rows")
        sid = row["security_id"]
        row_key = f"{key}/{sid}"
        require(code(sid) and (row["year"], row["signal"], row["date"]) == dated_key,
                row_key, "ROW_OUTSIDE_DATED_SLICE")
        require(sid not in coverage, row_key, "DUPLICATE_DAILY_KEY")
        coverage[sid] = count(row["event_rows"], row_key)
        if row["ordinal"]:
            number = count(row["ordinal"], row_key, 1)
            require(number <= 16 and number not in ordinals, row_key, "INVALID_ACTIVE_ORDINAL")
            ordinals[number] = sid
    require([ordinals.get(i) for i in range(1, 17)] == active, key, "ACTIVE_ORDER_MISMATCH")
    return coverage


def select_events(events, dated_key, key, coverage):
    require(isinstance(events, list), key, "MISSING_EVENTS")
    indexed = {}
    counts = Counter()
    for row in events:
        record(row, EVENT_FIELDS, f"{key}/events")
        sid, kind = row["security_id"], row["kind"]
        event_key = f"{key}/{sid}/{kind}"
        require(sid in coverage and bool(kind) and row["trading"] == "1"
                and (row["year"], row["signal"], row["date"]) == dated_key,
                event_key, "EVENT_OUTSIDE_DATED_SLICE")
        require((sid, kind) not in indexed, event_key, "DUPLICATE_EVENT")
        indexed[sid, kind] = dict(row)
        counts[sid] += count(row["rows"], event_key, 1)
    for sid, expected in coverage.items():
        require(counts[sid] == expected, f"{key}/{sid}", "COVERAGE_EVENT_MISMATCH")
    return [indexed[pair] for pair in sorted(indexed)]


def select(query):
    """Проверяет только запрошенную сессию и сохраняет исходные условия событий."""
    try:
        dated_key, key, active = scope(query)
        coverage = select_rows(query.get("rows"), dated_key, key, active)
        events = select_events(query.get("events"), dated_key, key, coverage)
        ids = sorted(coverage)
        year, signal, day = dated_key
        return {
            "status": "OK", "year": year, "signal": signal, "date": day, "active": list(active),
            "payload": {"ids": ids, "coverage": {sid: coverage[sid] for sid in ids}, "events": events},
        }
    except SliceError as error:
        return {"status": "STOP", "issues": [error.issue]}
