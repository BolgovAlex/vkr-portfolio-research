"""Права на входящем остатке R82, перенос закрепленного адаптера R81."""

from bisect import bisect_left
from datetime import date
from decimal import Decimal, InvalidOperation
import hashlib
import json
import re


MODELS = ("H", "B", "M")
END = {"2019": "2019-12-31", "2021": "2021-12-31"}
MICRO = 1_000_000
OUTSIDE = "OUTSIDE"
UNKNOWN = "UNKNOWN"
SYNTHETIC_SECURITY = re.compile(r"CUSIP\.ZZ[0-9]{7}")
EVENT_FIELDS = (
    "year", "signal", "date", "security_id", "trading", "kind", "rows", "status", "cash_usd", "ratio", "scheduled",
)


class ContractError(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(f"{status} {key} {reason}")
        self.status = status
        self.issue = {"key": key, "reason": reason}


def require(condition, key, reason, status="STOP"):
    if not condition:
        raise ContractError(status, key, reason)


def iso(value, key):
    try:
        canonical = date.fromisoformat(value).isoformat()
    except (ValueError, TypeError):
        raise ContractError("STOP", key, "INVALID_DATE") from None
    require(canonical == value, key, "INVALID_DATE")
    return value


def nonnegative(value, key):
    require(type(value) is int and value >= 0, key, "EXPECTED_NONNEGATIVE_INTEGER")
    return value


def field(record, name, key, status="STOP"):
    require(name in record, key, f"MISSING_FIELD/{name}", status)
    return record[name]


def rows(value, key):
    require(isinstance(value, list) and all(isinstance(row, dict) for row in value), key, "EXPECTED_ROW_LIST")
    return value


def require_synthetic_security(sid, key):
    require(isinstance(sid, str) and SYNTHETIC_SECURITY.fullmatch(sid) is not None,
            f"{key}/{sid}", "INVALID_SYNTHETIC_SECURITY")


def validate_paid_at_close(record, key):
    if "paid_at_close" in record:
        for item in rows(record["paid_at_close"], key):
            require_synthetic_security(item.get("security_id"), key)


def plan_close(trading, planned):
    if planned == OUTSIDE:
        return None
    i = bisect_left(trading, planned)
    return trading[i] if i < len(trading) else None


def read_calendar(value, year, signal, day):
    start = f"{int(year) - 1}-12-31"
    key = f"{year}/{day}"
    trading, signals = [], []
    previous = None
    for row in rows(value, "calendar"):
        session = iso(row.get("date"), "calendar")
        row_key = f"{year}/{session}"
        require(row.get("year") == year and start <= session <= END[year], row_key, "CALENDAR_START_MISMATCH")
        flags = tuple(row.get(name) for name in ("trading", "settlement", "signal"))
        require(all(flag in ("0", "1") for flag in flags), row_key, "INVALID_CALENDAR_FLAGS")
        if previous is None:
            require(session == start, key, "MISSING_START_DATE", UNKNOWN)
        else:
            gap = (date.fromisoformat(session) - date.fromisoformat(previous)).days
            require(gap > 0, row_key, "DUPLICATE_OR_UNORDERED_CALENDAR")
            require(gap == 1, row_key, "CALENDAR_GAP", UNKNOWN)
        if flags[0] == "1":
            trading.append(session)
        if flags[2] == "1":
            require(flags[0] == "1", row_key, "SIGNAL_OUTSIDE_TRADING_SESSION")
            signals.append(session)
        previous = session
    require(bool(trading) and previous is not None and day <= previous, key, "MISSING_SESSION", UNKNOWN)
    require(trading[0] == start and signals and signals[0] == start, key, "INVALID_START_CALENDAR")
    i = bisect_left(trading, day)
    require(i > 0 and i < len(trading) and trading[i] == day, key, "EXPECTED_DAILY_TRADING_SESSION")
    j = bisect_left(signals, day)
    require(j > 0 and signals[j - 1] == signal, key, "SIGNAL_WINDOW_MISMATCH")
    return trading, trading[i - 1], start


def validate_plan(planned, origin, year, key):
    if planned != OUTSIDE:
        iso(planned, key)
        require(origin <= planned <= END[year], key, "PLAN_NOT_WITHIN_START_USE_OUTSIDE")
    return planned


def claim_key(row):
    return row["security_id"], row["origin"]


def prior_amounts(account, model, prior, start, year, trading):
    require(isinstance(account, dict) and account.get("model") == model and account.get("date") == prior,
            "account", "BOOK_OR_PREVIOUS_CLOSE_MISMATCH")
    stock = field(account, "stock", "account")
    marks = field(account, "marks_cents", "account")
    cash = nonnegative(field(account, "cash_micro", "account"), "account/cash_micro")
    nav = nonnegative(field(account, "nav_micro", "account"), "account/nav_micro")
    require(isinstance(stock, dict) and isinstance(marks, dict), "account/stock", "STOCK_AND_MARKS_MISMATCH")
    for name, mapping in (("stock", stock), ("marks_cents", marks)):
        for sid in mapping:
            require_synthetic_security(sid, f"account/{name}")
    require(stock.keys() == marks.keys(), "account/stock", "STOCK_AND_MARKS_MISMATCH")
    validate_paid_at_close(account, "account/paid_at_close")
    equity = 0
    for sid, held in stock.items():
        key = f"account/{sid}"
        require(nonnegative(held, key) > 0 and nonnegative(marks[sid], key) > 0,
                key, "EXPECTED_POSITIVE_STOCK_AND_PRICE")
        equity += held * marks[sid] * 10_000

    pending = field(account, "unsettled", "account")
    rights = field(account, "rights", "account")
    pending_and_rights = 0
    sessions = set(trading)
    for group, values, date_field in (("rights", rights, "planned"), ("unsettled", pending, "release")):
        seen = set()
        for row in rows(values, group):
            sid, origin = row.get("security_id"), row.get("origin")
            key = f"{year}/{group}/{origin}/{sid}"
            require_synthetic_security(sid, f"{year}/{group}/{origin}")
            iso(origin, key)
            require(start < origin <= prior and origin in sessions, key, "ORIGIN_OUTSIDE_VERIFIED_START")
            require((sid, origin) not in seen, key, "DUPLICATE_PRIOR_KEY")
            seen.add((sid, origin))
            amount = nonnegative(field(row, "amount_micro", key), key)
            due = field(row, date_field, key)
            if group == "rights":
                validate_plan(due, origin, year, key)
                close = plan_close(trading, due)
                require(close is None or close > prior, key, "RIGHT_DUE_BY_PREVIOUS_CLOSE")
            elif due != OUTSIDE:
                iso(due, key)
                require(origin < due <= END[year] and due > prior, key, "RELEASE_OUTSIDE_OPEN_QUEUE")
                require(due > trading[-1] or due in sessions, key, "RELEASE_NOT_TRADING_OPEN")
            pending_and_rights += amount
    require(nav == cash + equity + pending_and_rights, "account/nav_micro", "NAV_MISMATCH")
    if prior == start:
        require(cash == nav == 100_000 * MICRO and not (stock or pending or rights), "account", "INVALID_START_STATE")
    return stock, rights


def tape(year, signal, day, ids, coverage, events):
    prefix = f"{year}/{day}"
    require(isinstance(ids, list) and bool(ids) and all(isinstance(sid, str) and sid for sid in ids),
            prefix, "EXPECTED_NONEMPTY_ID_LIST")
    for sid in ids:
        require_synthetic_security(sid, f"{prefix}/ids")
    securities = set(ids)
    require(len(securities) == len(ids), prefix, "DUPLICATE_ID")
    require(isinstance(coverage, dict), prefix, "EXPECTED_COVERAGE_MAP")
    for sid in coverage:
        require_synthetic_security(sid, f"{prefix}/coverage")
    require(coverage.keys() <= securities, prefix, "COVERAGE_OUTSIDE_IDS")
    source = {}
    counts = {}
    for event in rows(events, "events"):
        sid = event.get("security_id")
        key = f"{prefix}/{sid}"
        require(event.keys() == set(EVENT_FIELDS) and all(isinstance(value, str) for value in event.values()),
                key, "INVALID_EVENT_ROW")
        require_synthetic_security(sid, f"{prefix}/events")
        require(event["year"] == year and event["signal"] == signal and event["date"] == day
                and event["trading"] == "1" and sid in securities, key, "EVENT_OUTSIDE_DATED_SLICE")
        event_key = (sid, event["kind"])
        require(event_key not in source, key, "DUPLICATE_EVENT")
        require(event["rows"].isascii() and event["rows"].isdigit(), key, "INVALID_EVENT_COUNT")
        try:
            count = int(event["rows"])
        except ValueError:
            raise ContractError("STOP", key, "INVALID_EVENT_COUNT") from None
        require(count > 0, key, "INVALID_EVENT_COUNT")
        source[event_key] = event
        counts[sid] = counts.get(sid, 0) + count
    for sid in sorted(securities):
        key = f"{prefix}/{sid}"
        require(sid in coverage, key, "MISSING_COVERAGE", UNKNOWN)
        require(nonnegative(coverage[sid], key) == counts.get(sid, 0), key, "COVERAGE_EVENT_MISMATCH")
    ordered = [source[key] for key in sorted(source)]
    signed = {"universe": sorted(securities), "date": day, "events": ordered}
    digest = hashlib.sha256(json.dumps(signed, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()
    return securities, ordered, {
        "coverage_keys": len(securities), "registered_events": len(ordered), "coverage_sha256": digest,
    }


def per_share_micro(value, key):
    try:
        amount = Decimal(value)
    except (InvalidOperation, TypeError, ValueError):
        raise ContractError("STOP", key, "INVALID_DIVIDEND_AMOUNT") from None
    require(amount.is_finite() and amount >= 0, key, "INVALID_DIVIDEND_AMOUNT")
    numerator, denominator = amount.as_integer_ratio()
    micro, remainder = divmod(numerator * MICRO, denominator)
    require(remainder == 0, key, "SUB_MICRO_DIVIDEND_AMOUNT")
    return micro


def event_terms(event, year, key):
    if event["kind"] == "splits" or event["ratio"]:
        raise ContractError("STOP", key, "UNRESOLVED_BASIS")
    if event["kind"] != "dividends" or event["status"] != "CONDITIONAL":
        raise ContractError("STOP", key, "UNSUPPORTED_EVENT_TERMS")
    require(int(event["rows"]) == 1, key, "MULTIPLE_SOURCE_EVENTS")
    planned = event["scheduled"]
    require(bool(planned) and bool(event["cash_usd"]), key, "MISSING_DIVIDEND_TERMS")
    return validate_plan(planned, event["date"], year, key), per_share_micro(event["cash_usd"], key)


def _rights(request):
    require(isinstance(request, dict) and request.get("op") == "rights", "op", "EXPECTED_RIGHTS")
    require(request.get("synthetic") is True, "synthetic", "SYNTHETIC_REQUIRED")
    model, year = request.get("model"), request.get("year")
    require(model in MODELS, "model", "UNKNOWN_BOOK")
    require(isinstance(year, str) and year in END, "year", "UNKNOWN_START")
    day, signal = iso(request.get("date"), "date"), iso(request.get("signal"), "signal")
    key = f"{year}/{day}"
    require(signal < day and day[:4] == year and day <= END[year], key, "INVALID_RIGHTS_DATE")
    validate_paid_at_close(request, f"{key}/paid_at_close")
    trading, prior, start = read_calendar(field(request, "calendar", key, UNKNOWN), year, signal, day)
    stock, old_rights = prior_amounts(field(request, "account", key, UNKNOWN), model, prior, start, year, trading)
    ids, events, metadata = tape(
        year, signal, day, *(field(request, name, key, UNKNOWN) for name in ("ids", "coverage", "events")),
    )
    outside = sorted(stock.keys() - ids)
    require(not outside, f"{key}/{outside[0]}" if outside else key, "HELD_ISSUE_OUTSIDE_COVERAGE", UNKNOWN)

    earned, diagnostics = [], []
    for event in events:
        sid = event["security_id"]
        event_key = f"{key}/{sid}"
        quantity = stock.get(sid, 0)
        try:
            planned, per_share = event_terms(event, year, event_key)
        except ContractError as error:
            if quantity:
                raise
            diagnostics.append({
                **error.issue, "status": UNKNOWN, "source_status": event["status"], "quantity_before": 0,
            })
            continue
        if quantity == 0:
            diagnostics.append({
                "key": event_key, "reason": "NO_INCOMING_POSITION", "status": "OK",
                "source_status": event["status"], "quantity_before": 0,
            })
            continue
        earned.append({"security_id": sid, "origin": day, "planned": planned, "amount_micro": quantity * per_share})

    remaining, paid = [], []
    for row in sorted([*old_rights, *earned], key=claim_key):
        claim = {name: row[name] for name in ("security_id", "origin", "planned", "amount_micro")}
        target = paid if plan_close(trading, claim["planned"]) == day else remaining
        target.append(claim)
    return {
        "status": "OK", "rights": remaining, "earned": earned, "paid": paid,
        "earned_micro": sum(row["amount_micro"] for row in earned),
        "paid_micro": sum(row["amount_micro"] for row in paid), "diagnostics": diagnostics,
        "actual_payment_date": UNKNOWN, "actual_payment_amount_micro": UNKNOWN, "actual_spendability": UNKNOWN,
        **metadata,
    }


def process(request, work=None):
    """Обрабатывает только вымышленное состояние и датированный срез событий."""
    try:
        return _rights(request)
    except ContractError as error:
        return {"status": error.status, "issues": [error.issue]}
