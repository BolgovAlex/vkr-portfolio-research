"""R58.1, права на одну сессию в условной модели PLAN_CLOSE"""

import hashlib
import json
from bisect import bisect_left
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import NamedTuple

MODELS = ("H", "B", "M")
START = "2019-12-31"
MICRO = 1_000_000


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
    except (ValueError, TypeError) as exc:
        raise ContractError("STOP", key, "INVALID_DATE") from exc
    require(canonical == value, key, "INVALID_DATE")
    return value


def nonnegative(value, key):
    require(type(value) is int and value >= 0, key, "EXPECTED_NONNEGATIVE_INTEGER")
    return value


def field(record, key, context):
    require(key in record, context, f"MISSING_FIELD/{key}")
    return record[key]


def rows(source, key):
    require(isinstance(source, list) and all(isinstance(row, dict) for row in source), key, "EXPECTED_ROW_LIST")
    return source


def plan_close(days, planned):
    """Первое модельное закрытие в срок или позже, None за краем календаря"""
    index = bisect_left(days, planned)
    return days[index] if index < len(days) else None


def tape(signal, day, universe, coverage, events):
    """Сверка среза с полной вселенной окна и хеш по соглашению штаба"""
    require(bool(universe), f"{signal}/universe", "MISSING_UNIVERSE", "UNKNOWN")
    securities = set()
    for row in rows(universe, "universe"):
        sid = row.get("security_id")
        require(isinstance(sid, str) and sid and row.get("signal") == signal
                and row.get("active") in ("0", "1"), f"{signal}/universe", "INVALID_UNIVERSE_ROW")
        require(sid not in securities, f"{signal}/{sid}", "DUPLICATE_UNIVERSE_KEY")
        securities.add(sid)

    def index(source, group):
        result = {}
        for row in rows(source, group):
            sid = row.get("security_id")
            key = f"{day}/{sid}"
            require(isinstance(sid, str) and sid in securities and row.get("date") == day
                    and row.get("signal") == signal, key, f"KEY_OUTSIDE_SLICE/{group}")
            require(sid not in result, key, f"DUPLICATE_KEY/{group}")
            result[sid] = row
        return result

    covered = index(coverage, "coverage")
    reported = index(events, "events")
    for sid in sorted(securities):
        key = f"{day}/{sid}"
        require(sid in covered, key, "MISSING_COVERAGE", "UNKNOWN")
        count, status = ("1", "REPORTED") if sid in reported else ("0", "NO_SOURCE_ROW")
        row = covered[sid]
        require(row.get("event_rows") == count and row.get("source_observation") == status,
                key, "COVERAGE_EVENT_MISMATCH")
    ordered = [reported[sid] for sid in sorted(reported)]
    signed = {"universe": sorted(securities), "date": day, "events": ordered}
    digest = hashlib.sha256(json.dumps(signed, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    metadata = {"coverage_keys": len(securities), "registered_events": len(ordered), "coverage_sha256": digest}
    return securities, ordered, metadata


class Terms(NamedTuple):
    status: str
    planned: str | None
    per_share_micro: int | None
    reason: str


def event_terms(event):
    key = f"{event['date']}/{event['security_id']}"
    for flag in ("basis_failure", "cash_failure"):
        require(event.get(flag) in ("True", "False"), key, f"INVALID_EVENT_FLAG/{flag}")
    if event["basis_failure"] == "True" or event.get("event_type") == "splits":
        return Terms("STOP", None, None, "UNRESOLVED_BASIS")
    if (event.get("event_type") != "dividends" or event.get("usability") != "CONDITIONAL"
            or event.get("source_status") != "cash_amount_and_payable_supported" or event["cash_failure"] == "True"):
        return Terms("STOP", None, None, "UNSUPPORTED_EVENT_TERMS")
    planned, value = event.get("scheduled_date"), event.get("cash_per_share_usd")
    if planned in (None, "") or value in (None, ""):
        return Terms("UNKNOWN", None, None, "MISSING_DIVIDEND_TERMS")
    iso(planned, key)
    require(planned >= event["date"], key, "PAY_PLAN_BEFORE_ORIGIN")
    require(isinstance(value, str), key, "INVALID_DIVIDEND_AMOUNT")
    try:
        amount = Decimal(value)
    except InvalidOperation as exc:
        raise ContractError("STOP", key, "INVALID_DIVIDEND_AMOUNT") from exc
    require(amount.is_finite() and amount >= 0, key, "INVALID_DIVIDEND_AMOUNT")
    numerator, denominator = amount.as_integer_ratio()
    micro, remainder = divmod(numerator * MICRO, denominator)
    require(remainder == 0, key, "SUB_MICRO_DIVIDEND_AMOUNT")
    return Terms("OK", planned, micro, "")


def right_key(row):
    return row["security_id"], row["origin"]


def prior_amounts(account, model, prior):
    require(isinstance(account, dict) and account.get("model") == model and account.get("date") == prior,
            "account", "BOOK_OR_PREVIOUS_CLOSE_MISMATCH")
    stock = field(account, "stock", "account")
    marks = field(account, "marks_cents", "account")
    cash = nonnegative(field(account, "cash_micro", "account"), "account/cash_micro")
    nav = nonnegative(field(account, "nav_micro", "account"), "account/nav_micro")
    require(isinstance(stock, dict) and isinstance(marks, dict) and stock.keys() == marks.keys(),
            "account/stock", "STOCK_AND_MARKS_MISMATCH")
    equity = 0
    for sid, held in stock.items():
        require(isinstance(sid, str) and sid and nonnegative(held, sid) > 0
                and nonnegative(marks[sid], sid) > 0, f"account/{sid}", "EXPECTED_POSITIVE_STOCK_AND_PRICE")
        equity += held * marks[sid] * 10_000

    pending_and_rights = 0
    for group, due_key in (("rights", "planned"), ("unsettled", "release")):
        seen = set()
        for row in rows(field(account, group, "account"), group):
            sid, origin = row.get("security_id"), row.get("origin")
            key = f"{group}/{origin}/{sid}"
            require(isinstance(sid, str) and sid, key, "INVALID_SECURITY_ID")
            iso(origin, key)
            require(origin <= prior and (sid, origin) not in seen, key, "FUTURE_OR_DUPLICATE_ORIGIN")
            seen.add((sid, origin))
            amount = nonnegative(field(row, "amount_micro", key), key)
            due = field(row, due_key, key)
            if group == "rights" or due not in (None, "UNKNOWN", ""):
                iso(due, key)
                require(due >= origin, key, "DUE_BEFORE_ORIGIN")
            if group == "rights":
                require(due > prior, key, "RIGHT_DUE_BY_PREVIOUS_CLOSE")
            pending_and_rights += amount
    require(nav == cash + equity + pending_and_rights, "account/nav_micro", "NAV_MISMATCH")
    return stock


def _rights(request):
    require(isinstance(request, dict) and request.get("op") == "rights", "op", "EXPECTED_RIGHTS")
    model = request.get("model")
    require(model in MODELS, "model", "UNKNOWN_BOOK")
    day = iso(request.get("date"), "date")
    signal = iso(request.get("signal"), "signal")
    for name in ("days", "account", "universe", "coverage", "events"):
        require(name in request, name, "MISSING_SOURCE", "UNKNOWN")
    days = request["days"]
    require(isinstance(days, list), "days", "EXPECTED_DATE_LIST")
    for item in days:
        iso(item, "days")
    require(days == sorted(set(days)), "days", "DUPLICATE_OR_UNORDERED_SESSIONS")
    require(day in days, day, "MISSING_SESSION", "UNKNOWN")
    index = days.index(day)
    initial_signal = signal < days[0] and (signal == START or index == 0)
    require(signal < day and (signal in days or initial_signal), "signal", "INVALID_SIGNAL")
    prior = days[index - 1] if index else signal
    account = request["account"]
    stock = prior_amounts(account, model, prior)
    securities, events, metadata = tape(signal, day, request["universe"], request["coverage"], request["events"])
    outside = sorted(stock.keys() - securities)
    if outside:
        raise ContractError("UNKNOWN", f"{day}/{outside[0]}", "HELD_ISSUE_OUTSIDE_COVERAGE")

    earned, diagnostics = [], []
    for event in events:
        sid = event["security_id"]
        key = f"{day}/{sid}"
        quantity = stock.get(sid, 0)
        terms = event_terms(event)
        if terms.status != "OK":
            if quantity:
                raise ContractError(terms.status, key, terms.reason)
            diagnostics.append({"key": key, "reason": terms.reason, "status": "UNKNOWN", "quantity_before": 0})
            continue
        earned.append({"security_id": sid, "origin": day, "planned": terms.planned,
                       "amount_micro": quantity * terms.per_share_micro})
    remaining, paid = [], []
    for row in sorted([*account["rights"], *earned], key=right_key):
        claim = {key: row[key] for key in ("security_id", "origin", "planned", "amount_micro")}
        if plan_close(days, claim["planned"]) == day:
            paid.append(claim)
        else:
            remaining.append(claim)
    return {"status": "OK", "rights": remaining, "earned": earned, "paid": paid,
            "earned_micro": sum(row["amount_micro"] for row in earned),
            "paid_micro": sum(row["amount_micro"] for row in paid), "diagnostics": diagnostics,
            "actual_payment_date": "UNKNOWN", "actual_payment_amount_micro": "UNKNOWN", "actual_spendability": "UNKNOWN",
            **metadata}


def process(request):
    """Обрабатывает только переданную сессию и не меняет вход"""
    try:
        return _rights(request)
    except ContractError as error:
        return {"status": error.status, "issues": [error.issue]}
