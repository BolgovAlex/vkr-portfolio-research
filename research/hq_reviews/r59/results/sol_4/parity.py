"""Проверка номинальной и нулевой подготовки на всей закрепленной сетке"""

from bisect import bisect_left, bisect_right
from collections import Counter
from copy import deepcopy
from datetime import date
from decimal import Decimal, InvalidOperation


PRICE_FIELDS = {
    "marks": ("mark_usd",),
    "closes": ("source_close_usd", "admissible_close_usd"),
    "execution": ("source_close_usd", "admissible_close_usd"),
}
KEY_FIELDS = {
    "universe": ("signal", "security_id"),
    "marks": ("signal", "security_id"),
    "closes": ("signal", "date", "security_id"),
    "execution": ("signal", "date", "security_id"),
    "settlement": ("sale_date",),
}
UNKNOWN_DATE = (None, "", "UNKNOWN")


class ParityError(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(f"{key}: {reason}")
        self.status = status
        self.key = key
        self.reason = reason


def require(condition, key, reason):
    if not condition:
        raise ParityError("STOP", key, reason)


def admitted(source, row):
    if source == "marks":
        return row.get("nominal_mark_admitted") == "1"
    return row.get("admissible") == "OK"


def exact_cents(value, key):
    if not isinstance(value, str):
        raise ParityError("STOP", key, "PRICE_IS_NOT_A_CSV_STRING")
    try:
        price = Decimal(value)
    except InvalidOperation as error:
        raise ParityError("STOP", key, "INVALID_ADMITTED_PRICE") from error
    require(price.is_finite() and price > 0, key, "INVALID_ADMITTED_PRICE")
    numerator, denominator = price.as_integer_ratio()
    cents, remainder = divmod(numerator * 100, denominator)
    require(not remainder, key, "FRACTIONAL_CENT_IN_ADMITTED_PRICE")
    return cents


def indexed_rows(source, rows, location):
    require(isinstance(rows, list), location, "EXPECTED_SOURCE_LIST")
    result = {}
    for row in rows:
        require(isinstance(row, dict), location, "EXPECTED_SOURCE_ROW")
        key = tuple(row.get(field) for field in KEY_FIELDS[source])
        require(all(isinstance(value, str) and value for value in key), location, "INVALID_SOURCE_KEY")
        row_key = f"{location}/" + "/".join(key)
        require(key not in result, row_key, "DUPLICATE_SOURCE_KEY")
        normalized = dict(row)
        if source in PRICE_FIELDS and admitted(source, row):
            for field in PRICE_FIELDS[source]:
                normalized[field] = exact_cents(row.get(field), f"{row_key}/{field}")
        result[key] = normalized
    return result


def ensure_grid_keys(expected, actual, location):
    extra = set(actual) - expected
    require(not extra, location, f"OUTSIDE_SLICE {min(extra, default=())}")
    missing = expected - set(actual)
    if missing:
        row_key = "/".join(min(missing))
        raise ParityError("UNKNOWN", f"{location}/{row_key}", "SOURCE_GRID_KEY_MISSING")


def diagnostics(response, location):
    values = response.get("diagnostics", [])
    require(isinstance(values, list), location, "INVALID_DIAGNOSTICS")
    for record in values:
        require(isinstance(record, dict) and isinstance(record.get("key"), str)
                and isinstance(record.get("reason"), str) and isinstance(record.get("status", ""), str),
                location, "INVALID_DIAGNOSTIC")
    return sorted((record["key"], record["reason"], record.get("status", "")) for record in values)


def compare_request(process, request, sources, location):
    expected = {name: indexed_rows(name, request[name], location) for name in sources}
    observed = {}
    for path in ("nominal", "zero"):
        payload = deepcopy(request)
        payload["path"] = path
        answer = process(payload)
        require(payload == {**request, "path": path}, location, "REQUEST_MUTATION")
        require(isinstance(answer, dict), location, "INVALID_ADAPTER_RESPONSE")
        status = answer.get("status")
        if status != "OK":
            issues = answer.get("issues")
            if (status in ("STOP", "UNKNOWN") and isinstance(issues, list) and issues
                    and isinstance(issues[0], dict) and isinstance(issues[0].get("key"), str)
                    and isinstance(issues[0].get("reason"), str)):
                raise ParityError(status, issues[0]["key"], issues[0]["reason"])
            raise ParityError("STOP", location, "INVALID_ADAPTER_STATUS")
        prepared = answer if request["op"] == "marks" else answer.get("prices")
        require(isinstance(prepared, dict), location, "OUTPUT_SLICE_MISSING")
        if request["op"] == "prices":
            require(set(prepared) == set(sources), location, "INVALID_PRICES_FIELDS")
        result = {name: indexed_rows(name, prepared.get(name), location) for name in sources}
        for source in sources:
            diff = next(
                (key for key in sorted(expected[source].keys() | result[source].keys())
                 if expected[source].get(key) != result[source].get(key)),
                None,
            )
            if diff is not None:
                raise ParityError("STOP", f"{location}/" + "/".join(diff),
                                  f"{path.upper()}_{source.upper()}_SOURCE_MISMATCH")
        observed[path] = diagnostics(answer, location)
    require(observed["nominal"] == observed["zero"], location, "DIAGNOSTICS_PATH_MISMATCH")


def basis_unknown(source, row):
    if source == "marks":
        status = row.get("mark_status", "")
        return "basis" in status.lower() or "anchor" in status.lower()
    return (
        row.get("source_status") == "unresolved_price_basis"
        or row.get("basis_failure") == "true"
        or "BASIS_FAILURE" in row.get("reason", "")
    )


def source_counts(source, rows):
    unknown = [row for row in rows if not admitted(source, row)]
    return {
        f"{source}_keys": len(rows),
        f"{source}_known": len(rows) - len(unknown),
        f"{source}_unknown": len(unknown),
        f"{source}_basis_unknown": sum(basis_unknown(source, row) for row in unknown),
    }


def calendar_open(calendar, search):
    return calendar[search] if search < len(calendar) else None


def settlement_check(signal, day, first, rows, calendar, day_index):
    key = f"settlement/{day}"
    require(len(rows) <= 1, key, "DUPLICATE_SETTLEMENT")
    row = rows[0] if rows else {}
    require(not rows or row.get("sale_date") == day, key, "SETTLEMENT_OUTSIDE_SLICE")
    settlement = row.get("settlement_t_plus_2") or "UNKNOWN"
    at_or_after = row.get("first_open_on_or_after") or "UNKNOWN"
    release = row.get("first_open_strictly_after") or "UNKNOWN"
    index = day_index[day]
    second_session = calendar_open(calendar, index + 2)
    third_session = calendar_open(calendar, index + 3)
    settle_known = settlement not in UNKNOWN_DATE
    release_known = release not in UNKNOWN_DATE
    expected_release = None

    if settle_known:
        try:
            normalized = date.fromisoformat(settlement).isoformat()
        except (ValueError, TypeError) as error:
            raise ParityError("STOP", key, "INVALID_T_PLUS_2_DATE") from error
        require(settlement == normalized and settlement > day, key, "INVALID_T_PLUS_2_DATE")
        expected_at_or_after = calendar_open(calendar, bisect_left(calendar, settlement))
        expected_release = calendar_open(calendar, bisect_right(calendar, settlement))
        if at_or_after not in UNKNOWN_DATE:
            require(at_or_after == expected_at_or_after, key, "INVALID_FIRST_OPEN_ON_OR_AFTER")
    else:
        require(at_or_after in UNKNOWN_DATE, key, "FIRST_OPEN_WITH_UNKNOWN_T_PLUS_2")
    if release_known:
        require(release == expected_release, key, "INVALID_FIRST_OPEN_STRICTLY_AFTER")

    different = settle_known and settlement != second_session
    counts = {
        "settlement_keys": 1, "settlement_missing_rows": int(not rows),
        "settlement_t_plus_2_known": int(settle_known), "settlement_t_plus_2_unknown": int(not settle_known),
        "release_known": int(release_known), "release_unknown": int(not release_known),
        "settlement_vs_sessions_differences": int(different),
        "first_session_settlement_vs_sessions_differences": int(different and day == first),
        "first_session_release_known": int(release_known and day == first),
    }
    issue, difference = None, None
    if not (settle_known and release_known):
        if not rows:
            reason = "SETTLEMENT_SOURCE_MISSING"
        elif not settle_known and second_session is None:
            reason = "T_PLUS_2_AFTER_CALENDAR"
        elif settle_known and expected_release is None:
            reason = "RELEASE_AFTER_CALENDAR"
        else:
            reason = "SETTLEMENT_SOURCE_UNKNOWN"
        issue = {
            "signal": signal, "sale_date": day, "status": "UNKNOWN", "settlement_t_plus_2": settlement,
            "first_open_on_or_after": at_or_after, "first_open_strictly_after": release, "reason": reason,
        }
    if different:
        difference = {
            "signal": signal, "sale_date": day, "first_session": int(day == first),
            "settlement_t_plus_2": settlement, "first_open_strictly_after": release,
            "second_trading_session_after_sale": second_session,
            "third_trading_session_after_sale": third_session,
        }
    return counts, issue, difference

def parity_tables(grid, sources, process):
    """Сравнивает независимые ответы с переданными исходными значениями"""
    calendar = [day for signal in sorted(grid) for day in grid[signal][0]]
    require(calendar and calendar == sorted(set(calendar)), "calendar", "INVALID_SESSION_ORDER")
    day_index = {day: index for index, day in enumerate(calendar)}
    parity, settlement_gaps, settlement_calendar = [], [], []
    for signal, (days, ids) in sorted(grid.items()):
        first = days[0]
        scope = {"signal": signal, "universe": sources["universe"].get(signal, [])}
        member_keys = {(signal, issue) for issue in ids}
        members = indexed_rows("universe", scope["universe"], f"universe/{signal}")
        ensure_grid_keys(member_keys, members, "universe")

        marks = sources["marks"].get(signal, [])
        mark_keys = indexed_rows("marks", marks, f"marks/{signal}")
        ensure_grid_keys(member_keys, mark_keys, "marks")
        compare_request(process, {**scope, "op": "marks", "date": signal, "marks": marks},
                        ("marks",), f"marks/{signal}")

        counts = Counter(source_counts("marks", marks))
        for day in days:
            key = signal, day
            closes = sources["closes"].get(key, [])
            execution = sources["execution"].get(key, [])
            settlement = sources["settlement"].get(day, [])
            daily_keys = {(signal, day, issue) for issue in ids}
            close_keys = indexed_rows("closes", closes, f"closes/{day}")
            execution_keys = indexed_rows("execution", execution, f"execution/{day}")
            ensure_grid_keys(daily_keys, close_keys, "closes")
            ensure_grid_keys(daily_keys if day == first else set(), execution_keys, "execution")
            request = {
                **scope, "op": "prices", "date": day, "closes": closes, "execution": execution,
                "settlement": settlement,
            }
            compare_request(process, request, ("closes", "execution", "settlement"), f"prices/{day}")

            settlement_counts, issue, difference = settlement_check(signal, day, first, settlement, calendar, day_index)
            counts.update(source_counts("closes", closes))
            counts.update(source_counts("execution", execution))
            counts.update(settlement_counts)
            if issue is not None:
                settlement_gaps.append(issue)
            if difference is not None:
                settlement_calendar.append(difference)

        parity.append({
            "signal": signal, "execution": first, "end": days[-1], "sessions": len(days),
            **dict(counts), "different_keys": 0, "status": "OK",
        })
    return {
        "parity.csv": parity, "settlement_gaps.csv": settlement_gaps,
        "settlement_calendar_differences.csv": settlement_calendar,
    }
