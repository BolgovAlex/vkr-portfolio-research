"""Датированные срезы цен для номинального пути и пути с нулевым сдвигом"""

from datetime import date
from decimal import Decimal, InvalidOperation
from fractions import Fraction


ZERO_FACTOR = 1 + Fraction(0, 10_000)
MARK_COLUMNS = frozenset("""
signal security_id active signal_at_utc next_session mark_usd ordinal last_active_signal
possible_prior_holding reentered universe_status admission strict_status source_next_session
nominal_mark_admitted mark_status execution_status source_symbol v1_security_id
membership_accession ticker_accession anchor_count anchor_accessions latest_anchor_session
latest_anchor_published_at_utc last_provider_basis_event provider_to_nominal_scale
max_relative_anchor_error
""".split())
PRICE_COLUMNS = frozenset("""
signal date security_id source_rows source_status source_close_usd share_factor_from_anchor
cash_failure basis_failure unit unit_evidence admissible admissible_close_usd reason
""".split())
SETTLEMENT_COLUMNS = frozenset("""
sale_date settlement_t_plus_2 first_open_on_or_after first_open_strictly_after
actual_cash_available r22_short_queue
""".split())
SETTLEMENT_FIELDS = ("settlement_t_plus_2", "first_open_on_or_after", "first_open_strictly_after")
EMPTY_DATE = (None, "", "UNKNOWN")


class InputIssue(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(f"{key}: {reason}")
        self.status = status
        self.key = key
        self.reason = reason


def require(condition, key, reason):
    if not condition:
        raise InputIssue("STOP", key, reason)


def iso(value, key):
    if not isinstance(value, str):
        raise InputIssue("STOP", key, "INVALID_DATE")
    try:
        normalized = date.fromisoformat(value).isoformat()
    except ValueError as error:
        raise InputIssue("STOP", key, "INVALID_DATE") from error
    require(normalized == value, key, "INVALID_DATE")
    return normalized


def cents(raw, key):
    if not isinstance(raw, str):
        raise InputIssue("STOP", key, "INVALID_PRICE_FIELD")
    try:
        value = Decimal(raw)
    except InvalidOperation as error:
        raise InputIssue("STOP", key, "INVALID_PRICE_FIELD") from error
    require(value.is_finite() and value > 0, key, "NONPOSITIVE_OR_NONFINITE_PRICE")
    numerator, denominator = value.as_integer_ratio()
    result, remainder = divmod(numerator * 100, denominator)
    require(not remainder, key, "NONINTEGER_CENTS")
    return result


def zero_usd(nominal_cents):
    scaled = nominal_cents * ZERO_FACTOR
    dollars, change = divmod(scaled.numerator, 100)
    return f"{dollars}.{change:02d}"


def csv_rows(rows, source, columns=None):
    if rows is None:
        raise InputIssue("UNKNOWN", source, "MISSING_SOURCE_SLICE")
    require(isinstance(rows, list) and all(isinstance(row, dict) for row in rows),
            source, "EXPECTED_CSV_ROWS")
    if columns is not None:
        for row in rows:
            require(row.keys() <= columns, source, "UNEXPECTED_CSV_COLUMN")
    return rows


def indexed(rows, source, signal, session=None):
    result = {}
    for row in rows:
        issue = row.get("security_id")
        if not isinstance(issue, str) or not issue.strip():
            raise InputIssue("STOP", source, "INVALID_SECURITY_ID")
        key = f"{source}/{signal}/{issue}" if session is None else f"{source}/{signal}/{session}/{issue}"
        require(row.get("signal") == signal and (session is None or row.get("date") == session),
                key, "ROW_OUTSIDE_REQUESTED_DATE")
        require(issue not in result, key, "DUPLICATE_KEY")
        result[issue] = row
    return result


def check_keys(index, universe, source):
    extra = sorted(index.keys() - universe.keys())
    if extra:
        raise InputIssue("STOP", f"{source}/{extra[0]}", "KEY_OUTSIDE_UNIVERSE")
    missing = sorted(universe.keys() - index.keys())
    if missing:
        raise InputIssue("UNKNOWN", f"{source}/{missing[0]}", "MISSING_REQUIRED_GRID_ROW")


def unknown(row, key, field, fallback):
    reason = row.get(field) or fallback
    require(isinstance(reason, str), key, "INVALID_SOURCE_REASON")
    return {"status": "UNKNOWN", "key": key, "reason": reason}


def prepare_marks(request, universe, signal, zero):
    rows = indexed(csv_rows(request.get("marks"), "marks", MARK_COLUMNS), "marks", signal)
    check_keys(rows, universe, f"marks/{signal}")
    result, diagnostics = [], []
    for issue, row in sorted(rows.items()):
        key = f"marks/{signal}/{issue}"
        admitted = row.get("nominal_mark_admitted")
        require(row.get("active") == universe[issue].get("active"), key, "ACTIVE_MEMBERSHIP_CONFLICT")
        prepared = dict(row)
        if admitted == "0":
            require(row.get("admission") == "UNKNOWN", key, "CONTRADICTORY_MARK_STATUS")
            diagnostics.append(unknown(row, key, "mark_status", "MARK_NOT_ADMITTED"))
        else:
            require(admitted == "1" and row.get("admission") == "CONDITIONAL"
                    and row.get("mark_status") == "conditional_nominal_close",
                    key, "INVALID_MARK_STATUS")
            value = cents(row.get("mark_usd"), key)
            if zero:
                prepared["mark_usd"] = zero_usd(value)
        result.append(prepared)
    return {"status": "OK", "marks": result, "diagnostics": diagnostics}


def admitted_price(row, key):
    require(row.get("admissible") == "OK", key, "INVALID_CLOSE_STATUS")
    require(row.get("source_rows") == "1" and row.get("unit") == "USD"
            and row.get("source_status") == "conditional_nominal_vendor_close"
            and str(row.get("cash_failure")).lower() == "false"
            and str(row.get("basis_failure")).lower() == "false",
            key, "CONTRADICTORY_CLOSE_EVIDENCE")
    raw_basis = row.get("share_factor_from_anchor")
    if not isinstance(raw_basis, str):
        raise InputIssue("STOP", key, "INVALID_SHARE_FACTOR")
    try:
        basis = Decimal(raw_basis)
    except InvalidOperation as error:
        raise InputIssue("STOP", key, "INVALID_SHARE_FACTOR") from error
    require(basis.is_finite() and basis == 1, key, "NONUNIT_SHARE_FACTOR")
    value = cents(row.get("source_close_usd"), key)
    require(value == cents(row.get("admissible_close_usd"), key), key, "CLOSE_VALUE_CONFLICT")
    return value


def prepare_quote_slice(request, universe, source, signal, session, zero):
    raw = csv_rows(request.get(source), source, PRICE_COLUMNS)
    header = f"{source}/{signal}/{session}"
    rows = indexed(raw, source, signal, session)
    # Календарь передает список исполнения только на первой сессии окна
    if source == "closes" or rows:
        check_keys(rows, universe, header)
    output, known, diagnostics = [], {}, []
    for issue, row in sorted(rows.items()):
        key = f"{header}/{issue}"
        prepared = dict(row)
        if row.get("admissible") == "UNKNOWN":
            diagnostics.append(unknown(row, key, "reason", "CLOSE_NOT_ADMITTED"))
        else:
            value = admitted_price(row, key)
            known[issue] = value
            if zero:
                prepared["source_close_usd"] = zero_usd(value)
                prepared["admissible_close_usd"] = zero_usd(value)
        output.append(prepared)
    return output, known, diagnostics


def prepare_settlement(request, session):
    source = f"settlement/{session}"
    raw = csv_rows(request.get("settlement", []), source, SETTLEMENT_COLUMNS)
    require(len(raw) <= 1, source, "DUPLICATE_KEY")
    diagnostics = []
    if not raw:
        return [], [{"status": "UNKNOWN", "key": source, "reason": "SETTLEMENT_SOURCE_MISSING"}]
    row = raw[0]
    require(row.get("sale_date") == session, source, "ROW_OUTSIDE_REQUESTED_DATE")
    parsed = {}
    for field in SETTLEMENT_FIELDS:
        value = row.get(field)
        key = f"{source}/{field}"
        if value in EMPTY_DATE:
            diagnostics.append({"status": "UNKNOWN", "key": key, "reason": "SETTLEMENT_DATE_UNKNOWN"})
        else:
            parsed[field] = iso(value, key)
    settled = parsed.get("settlement_t_plus_2")
    on_or_after = parsed.get("first_open_on_or_after")
    release = parsed.get("first_open_strictly_after")
    if settled is None:
        require(on_or_after is None and release is None, source, "RELEASE_WITHOUT_SETTLEMENT")
    else:
        require(settled > session and (on_or_after is None or on_or_after >= settled)
                and (release is None or release > settled)
                and (release is None or on_or_after is None or release >= on_or_after),
                source, "SETTLEMENT_ORDER_CONFLICT")
    return [dict(row)], diagnostics


def prepare_prices(request, universe, signal, session, zero):
    closes, known_marks, close_diagnostics = prepare_quote_slice(
        request, universe, "closes", signal, session, zero
    )
    execution, known_exec, exec_diagnostics = prepare_quote_slice(
        request, universe, "execution", signal, session, zero
    )
    for issue in sorted(known_marks.keys() & known_exec.keys()):
        require(known_marks[issue] == known_exec[issue], f"execution/{signal}/{session}/{issue}",
                "EXECUTION_CLOSE_CONFLICT")
    settlement, date_diagnostics = prepare_settlement(request, session)
    return {
        "status": "OK",
        "prices": {"closes": closes, "execution": execution, "settlement": settlement},
        "diagnostics": close_diagnostics + exec_diagnostics + date_diagnostics,
    }


def process(request):
    """Подготавливает одну дату из переданного запроса, сохраняя исходные статусы"""
    try:
        if not isinstance(request, dict):
            raise InputIssue("STOP", "request", "EXPECTED_OBJECT")
        op, path = request.get("op"), request.get("path")
        require(op in ("marks", "prices"), "op", "EXPECTED_MARKS_OR_PRICES")
        require(path in ("nominal", "zero"), "path", "INVALID_PATH")
        signal, session = iso(request.get("signal"), "signal"), iso(request.get("date"), "date")
        scope = {"op", "path", "signal", "date", "universe"}
        universe = indexed(csv_rows(request.get("universe"), "universe"), "universe", signal)
        require(bool(universe), f"universe/{signal}", "EMPTY_UNIVERSE")
        for issue, row in universe.items():
            require(row.get("active") in ("0", "1"), f"universe/{signal}/{issue}", "INVALID_ACTIVE_FLAG")
        if op == "marks":
            require(session == signal and request.keys() <= scope | {"marks"},
                    f"marks/{signal}", "DECISION_INPUT_OUTSIDE_SIGNAL")
            return prepare_marks(request, universe, signal, path == "zero")
        require(session > signal and request.keys() <= scope | {"closes", "execution", "settlement"},
                f"prices/{signal}/{session}", "SESSION_INPUT_OUTSIDE_SCOPE")
        return prepare_prices(request, universe, signal, session, path == "zero")
    except InputIssue as error:
        return {"status": error.status, "issues": [{"key": error.key, "reason": error.reason}]}
