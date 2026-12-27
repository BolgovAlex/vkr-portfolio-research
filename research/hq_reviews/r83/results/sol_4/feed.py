"""Датированный статический срез цен для сигнала или закрытия."""

from datetime import date


QUERY_FIELDS = frozenset({"year", "signal", "date", "active", "phase", "schedule", "rows"})
WINDOW_FIELDS = frozenset({"year", "signal", "next_session", "end", "slot", "replaced"})
MARK_FIELDS = frozenset({"year", "signal", "security_id", "ordinal", "rows", "status", "reason", "cents"})
CLOSE_FIELDS = MARK_FIELDS | {"date", "event_rows"}
STARTS = ("2019", "2021")
SLOTS = {str(number) for number in range(1, 13)}


class SliceError(ValueError):
    def __init__(self, key, reason):
        super().__init__(reason)
        self.issue = {"key": key, "reason": reason}


def _csv_record(record, fields):
    return isinstance(record, dict) and record.keys() == fields and all(
        isinstance(value, str) for value in record.values()
    )


def _iso_day(value, key):
    try:
        day = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise SliceError(key, "INVALID_DATE") from None
    if day.isoformat() != value:
        raise SliceError(key, "INVALID_DATE")
    return day


def _window(query):
    year, phase = query["year"], query["phase"]
    if year not in STARTS:
        raise SliceError("year", "UNSUPPORTED_START")
    if phase not in ("mark", "close"):
        raise SliceError("phase", "UNSUPPORTED_PHASE")

    schedule = query["schedule"]
    if not _csv_record(schedule, WINDOW_FIELDS):
        raise SliceError("schedule", "INVALID_SCHEDULE_SCHEMA")
    if (schedule["year"], schedule["signal"]) != (year, query["signal"]):
        raise SliceError("schedule", "SCHEDULE_KEY_MISMATCH")
    if schedule["slot"] not in SLOTS or schedule["replaced"] not in ("0", "1"):
        raise SliceError("schedule", "INVALID_WINDOW_METADATA")

    signal = _iso_day(query["signal"], "signal")
    day = _iso_day(query["date"], "date")
    first = _iso_day(schedule["next_session"], "schedule.next_session")
    end = _iso_day(schedule["end"], "schedule.end")
    start = int(year)
    anchor = date(start - 1, 12, 31)
    expected_start = signal == anchor if schedule["slot"] == "1" else signal.year == start
    if not expected_start or not (signal < first <= end) or first.year != start or end.year != start:
        raise SliceError("schedule", "INVALID_WINDOW_BOUNDS")
    if (phase == "mark" and day != signal) or (phase == "close" and not first <= day <= end):
        raise SliceError("date", "DATE_OUTSIDE_PHASE")


def _valid_code(code):
    return isinstance(code, str) and bool(code) and code == code.strip()


def _natural(value, key, reason):
    if not value.isascii() or not value.isdecimal():
        raise SliceError(key, reason)
    try:
        count = int(value)
    except ValueError:
        raise SliceError(key, reason) from None
    if str(count) != value:
        raise SliceError(key, reason)
    return count


def _price(row, code, closing):
    source_count = _natural(row["rows"], code, "INVALID_SOURCE_ROW_COUNT")
    if closing and row["event_rows"]:
        _natural(row["event_rows"], code, "INVALID_EVENT_ROW_COUNT")
    if not row["reason"].strip():
        raise SliceError(code, "EMPTY_PRICE_REASON")
    if row["status"] == "CONDITIONAL":
        cents = _natural(row["cents"], code, "INVALID_CONDITIONAL_PRICE")
        if cents <= 0 or source_count != 1:
            raise SliceError(code, "INVALID_CONDITIONAL_PRICE")
        return cents
    if row["status"] not in ("UNKNOWN", "STOP"):
        raise SliceError(code, "INVALID_PRICE_STATUS")
    if row["cents"]:
        raise SliceError(code, "PRICE_WITH_UNCONFIRMED_STATUS")
    return None


def _payload(query):
    active = query["active"]
    if (
        not isinstance(active, list) or len(active) != 16
        or not all(_valid_code(code) for code in active) or len(set(active)) != 16
    ):
        raise SliceError("active", "INVALID_ACTIVE_COMPOSITION")
    rows = query["rows"]
    if not isinstance(rows, list):
        raise SliceError("rows", "INVALID_ROWS_SCHEMA")

    ranks = {code: str(rank) for rank, code in enumerate(active, 1)}
    closing = query["phase"] == "close"
    fields = CLOSE_FIELDS if closing else MARK_FIELDS
    priced, missing = {}, {}
    seen = set()
    for row in rows:
        if not _csv_record(row, fields) or not _valid_code(row["security_id"]):
            raise SliceError("rows", "INVALID_ROW_SCHEMA")
        code = row["security_id"]
        if (row["year"], row["signal"]) != (query["year"], query["signal"]) or (
            closing and row["date"] != query["date"]
        ):
            raise SliceError(code, "ROW_KEY_MISMATCH")
        if code in seen:
            raise SliceError(code, "DUPLICATE_SECURITY")
        if row["ordinal"] != ranks.get(code, ""):
            raise SliceError(code, "ORDINAL_MISMATCH")
        seen.add(code)
        cents = _price(row, code, closing)
        if cents is None:
            missing[code] = row["reason"]
        else:
            priced[code] = cents

    for code in active:
        if code not in seen:
            raise SliceError(code, "MISSING_ACTIVE_ROW")
    return {
        "ids": sorted(seen),
        "cents": dict(sorted(priced.items())),
        "missing": dict(sorted(missing.items())),
    }


def select(query):
    """Проверить окно и выдать только цены и причины пробелов одной даты."""
    try:
        if not isinstance(query, dict) or query.keys() != QUERY_FIELDS:
            raise SliceError("query", "INVALID_QUERY_SCHEMA")
        _window(query)
        payload = _payload(query)
    except SliceError as error:
        return {"status": "STOP", "issues": [error.issue]}
    return {
        "status": "OK",
        "year": query["year"],
        "signal": query["signal"],
        "date": query["date"],
        "active": list(query["active"]),
        "payload": payload,
    }
