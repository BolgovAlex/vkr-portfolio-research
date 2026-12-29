"""Проверка прав и движения счета на подтвержденном префиксе R92."""

from bisect import bisect_right
from copy import deepcopy
from hashlib import sha256
import importlib.util
from pathlib import Path
import sys


def _load_rights_checks():
    path = Path(__file__).resolve().parents[3] / "r84/results/sol_3/analysis.py"
    pin = "3221866d9eb226304160ce6319ce68b2a21fd943137bdc3fb83ce59701e33f15"
    if sha256(path.read_bytes()).hexdigest() != pin:
        raise ImportError("R84_RIGHTS_ANALYSIS_HASH_MISMATCH")
    name = "_r92_sol3_pinned_rights_checks"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


base = _load_rights_checks()
CENT_MICRO = base.CENT_MICRO
MICRO = base.MICRO
UNKNOWN = base.UNKNOWN
OUTSIDE = base.OUTSIDE
AuditError = base.AuditError
_require = base._require
_field = base._field
_mapping = base._mapping
_rows = base._rows
_integer = base._integer
_security = base._security
_date = base._date
_bp = base._bp


class Calendar(base.Calendar):
    def __init__(self, year, rows):
        super().__init__(year, rows)
        self.settlement = tuple(r["date"] for r in rows if r["settlement"] == "1")

    def sales_open(self, trade_day):
        second = bisect_right(self.settlement, trade_day) + 1
        if second >= len(self.settlement):
            return OUTSIDE
        return self.strictly_after(self.sessions, self.settlement[second])


def _cents(mapping, key):
    prices = _mapping(mapping, key)
    for sid, value in prices.items():
        _security(sid, key)
        _integer(value, f"{key}/{sid}", 1)
    return prices


def _keyed_by_security(records, key):
    found = {}
    for item in _rows(records, key):
        sid = _security(_field(item, "security_id", key), key)
        _require(sid not in found, f"{key}/{sid}", "DUPLICATE_SECURITY_ROW")
        found[sid] = item
    return found


def _pending(account, calendar, at, key):
    index = {}
    for row in _rows(_field(account, "unsettled", key), f"{key}/unsettled"):
        sid = _security(_field(row, "security_id", key), key)
        origin = _field(row, "origin", key)
        release = _field(row, "release", key)
        _date(origin, key)
        if release != OUTSIDE:
            _date(release, key)
        claim = sid, origin
        claim_key = f"{key}/unsettled/{sid}/{origin}"
        _require(origin in calendar.sessions and origin <= at and claim not in index,
                 claim_key, "INVALID_OR_DUPLICATE_SALE_ORIGIN")
        _require(release == calendar.sales_open(origin) and (release == OUTSIDE or release > at),
                 claim_key, "INVALID_SALE_RELEASE")
        index[claim] = (release, _integer(_field(row, "amount_micro", claim_key), claim_key, 0))
    return index


def _prices_and_fills(entry, before, after, key):
    observation = _field(entry, "observation", key)
    close = _field(entry, "close", key)
    orders = _keyed_by_security(_field(entry, "orders", key), f"{key}/orders")
    fills = _keyed_by_security(_field(close, "fills", key), f"{key}/fills")
    _require(orders.keys() == fills.keys(), key, "FILL_KEYS_DIFFER_FROM_ORDERS")
    expected = before["stock"].keys() | orders.keys()
    marks = _cents(_field(observation, "prices_cents", key), f"{key}/observation/prices_cents")
    actual = _cents(_field(close, "prices_cents", key), f"{key}/close/prices_cents")
    missing = (expected - actual.keys()) | (expected - marks.keys())
    _require(not missing, f"{key}/{'|'.join(sorted(missing))}", "REQUIRED_CLOSE_MISSING", UNKNOWN)
    _require(actual.keys() == expected, key, "UNEXPECTED_CLOSE_KEYS")
    _require(all(actual[sid] == marks[sid] for sid in expected), key, "CLOSE_DIFFERS_FROM_OBSERVATION")
    _require(all(after["marks_cents"][sid] == actual[sid] for sid in after["stock"]),
             key, "ACCOUNT_MARKS_DIFFER_FROM_CLOSE")
    return orders, fills, actual


def _validate_fills(orders, fills, current, previous_stock, calendar, day, key):
    debit = 0
    sales = {}
    fees = 0
    for sid, fill in fills.items():
        order = orders[sid]
        address = f"{key}/fills/{sid}"
        held = _integer(_field(order, "held", address), address, 0)
        change = _integer(_field(order, "change", address), address)
        limit = _integer(_field(order, "limit_cents", address), address, 1)
        required = _field(order, "required_exit", address)
        _require(held == previous_stock.get(sid, 0) and change != 0 and type(required) is bool,
                 address, "ORDER_DIFFERS_FROM_OPENING_POSITION")
        _require(fill["change"] == change and _field(fill, "required_exit", address) is required,
                 address, "FILL_DIFFERS_FROM_ORDER")
        qty, fee = fill["filled"], fill["fee_micro"]
        release = _field(fill, "release", address)
        if qty:
            price = fill["price_cents"]
            _require(price == current[sid], address, "FILL_PRICE_DIFFERS_FROM_CLOSE")
            _require(price <= limit if qty > 0 else price >= limit, address, "FILL_OUTSIDE_LIMIT")
            principal = abs(qty) * price * CENT_MICRO
            if qty > 0:
                debit += principal + fee
            else:
                _require(release == calendar.sales_open(day), address, "SALE_RELEASE_DIFFERS_FROM_CALENDAR")
                sales[sid, day] = (release, principal - fee)
        if qty >= 0:
            _require(release is None, address, "RELEASE_WITHOUT_SALE")
        fees += fee
    return debit, sales, fees


def _price_changes(before, after, current, year, day, signal):
    rows = []
    for sid in sorted(before["stock"].keys() | after["stock"].keys()):
        q = before["stock"].get(sid, 0)
        previous = before["marks_cents"].get(sid)
        price = current[sid]
        marked_change = q * (price - previous) * CENT_MICRO if q else 0
        rows.append({
            "year": year, "date": day, "signal": signal, "security_id": sid,
            "quantity_before": q, "quantity_after": after["stock"].get(sid, 0),
            "previous_mark_cents": previous, "close_cents": price,
            "price_change_micro": marked_change,
        })
    return rows


def _audit_money(entry, before, after, calendar, day, record):
    key = f"{calendar.year}/{day}"
    orders, fills, prices = _prices_and_fills(entry, before, after, key)
    debited, sales, fees = _validate_fills(orders, fills, prices, before["stock"], calendar, day, key)
    reserve = _integer(_field(entry, "reserve_micro", key), f"{key}/reserve_micro", 0)
    _require(debited <= reserve <= before["cash_micro"], key, "BUY_RESERVE_EXCEEDS_OPENING_CASH")
    pending = _pending(before, calendar, before["date"], f"{key}/before")
    released = sum(x[1] for x in pending.values() if x[0] == day)
    closing_sales = {k: v for k, v in pending.items() if v[0] != day}
    _require(closing_sales.keys().isdisjoint(sales), key, "DUPLICATE_NEW_SALE")
    _require(_pending(after, calendar, day, f"{key}/after") == closing_sales | sales,
             key, "SALE_QUEUE_DIFFERS_FROM_FILLS")
    returned = entry["day"]
    _require(_integer(_field(returned, "released_micro", key), key, 0) == released,
             key, "SALE_RELEASE_AMOUNT_MISMATCH")
    _require(_integer(_field(returned, "fees_micro", key), key, 0) == fees,
             key, "DAY_FEES_DIFFER_FROM_FILLS")
    cash_before_rights = before["cash_micro"] + released - debited
    _require(cash_before_rights == record["cash_before_payment_micro"]
             and after["cash_micro"] == cash_before_rights + record["paid_micro"],
             key, "INDEPENDENT_CASH_TRANSITION_MISMATCH")

    marks = _price_changes(before, after, prices, calendar.year, day, record["signal"])
    price_change = sum(r["price_change_micro"] for r in marks)
    nav_change = after["nav_micro"] - before["nav_micro"]
    expected_change = price_change + record["earned_micro"] - fees
    _require(nav_change == expected_change, key, "INDEPENDENT_NAV_TRANSITION_MISMATCH")
    record.update({
        "opening_nav_micro": before["nav_micro"], "opening_cash_micro": before["cash_micro"],
        "closing_equity_micro": sum(q * prices[sid] * CENT_MICRO for sid, q in after["stock"].items()),
        "closing_unsettled_micro": sum(v[1] for v in closing_sales.values()) + sum(v[1] for v in sales.values()),
        "filled_orders": sum(r["filled"] != 0 for r in fills.values()), "buy_debit_micro": debited,
        "new_net_sale_receivable_micro": sum(v[1] for v in sales.values()), "released_sales_micro": released,
        "fees_micro": fees, "price_change_micro": price_change, "nav_change_micro": nav_change,
        "independent_nav_change_micro": expected_change, "nav_identity_residual_micro": nav_change - expected_change,
        "double_income_nav_error_bp_of_opening_nav": _bp(record["paid_micro"], before["nav_micro"]),
        "premature_cash_error_micro": record["paid_micro"],
        "premature_cash_error_bp_of_opening_nav": _bp(record["paid_micro"], before["nav_micro"]),
        "premature_cash_nav_error_micro": 0,
    })
    return marks


def _header(path):
    path = _mapping(path, "path")
    year, model = _field(path, "year", "path"), _field(path, "model", "path")
    _require(year in base.YEARS and model in ("H", "B", "M"), "path", "INVALID_START_OR_MODEL")
    status = _field(path, "status", "path")
    _require(status in ("OK", "STOP", UNKNOWN), "path/status", "INVALID_PATH_STATUS")
    issues = _rows(_field(path, "issues", "path"), "path/issues")
    _require((status == "OK") == (not issues), "path/issues", "ISSUES_STATUS_MISMATCH")
    issues = [{name: _field(issue, name, "path/issues") for name in ("key", "reason")} for issue in issues]
    _require(all(isinstance(v, str) and v for item in issues for v in item.values()), "path/issues", "INVALID_ISSUE")
    stop = {name: _field(path, name, "path") for name in ("stop_date", "stop_op")} if issues else {}
    prefix = path.get("prefix", False)
    _require(type(prefix) is bool, "path/prefix", "INVALID_PREFIX_FLAG")
    calendar = Calendar(year, _field(path, "calendar", "path"))
    initial_account = _field(path, "initial", "path")
    initial = base._ledger(initial_account, model, calendar.start, calendar, "initial")
    _pending(initial_account, calendar, calendar.start, "initial")
    days = _field(path, "days", "path")
    _require(isinstance(days, list), "path/days", "EXPECTED_DAY_LIST")
    return year, model, status, issues, stop, prefix, calendar, initial_account, initial, days


def _claim_availability(claims, boundary):
    for row in claims:
        opening = row["available_open"]
        confirmed = opening
        if opening not in (OUTSIDE, UNKNOWN) and opening > boundary:
            confirmed = UNKNOWN
        row["first_confirmed_available_open"] = confirmed
        row["observation_end"] = boundary
    return claims


def summarize(path):
    """Проверить подтвержденные дни по контракту R84 с переоценкой R92."""
    try:
        year, model, status, issues, stop, prefix, calendar, initial_account, initial, days = _header(path)
    except AuditError as error:
        return {"status": error.status, "issues": [error.issue]}

    history = {key: (claim, "INITIAL") for key, claim in initial.rights.items()}
    paid_dates, recorded_signals = {}, set()
    before = initial_account
    previous, daily, events, valuation = initial, [], [], []
    for index, entry in enumerate(days):
        if index >= len(calendar.sessions):
            status, issues = "STOP", [{"key": "path/days", "reason": "DAYS_AFTER_YEAR_END"}]
            stop = {"stop_date": calendar.end, "stop_op": "rights_analysis"}
            break
        day = calendar.sessions[index]
        try:
            after, earned, paid, event_rows, record, decision_logged = base._audit_day(
                entry, previous, calendar, model, day
            )
            after_account = entry["day"]["account"]
            day_marks = _audit_money(entry, before, after_account, calendar, day, record)
        except AuditError as error:
            status, issues = error.status, [error.issue]
            stop = {"stop_date": day, "stop_op": "rights_analysis"}
            break
        history.update({key: (claim, "EARNED") for key, claim in earned.items()})
        paid_dates.update(dict.fromkeys(paid, day))
        if decision_logged:
            recorded_signals.add(record["signal"])
        daily.append(record)
        events.extend(event_rows)
        valuation.extend(day_marks)
        previous, before = after, after_account

    boundary = before["date"]
    completed = status == "OK" and len(daily) == len(calendar.sessions)
    if status == "OK" and not completed and not prefix:
        next_day = calendar.sessions[len(daily)]
        status, issues = UNKNOWN, [{"key": next_day, "reason": "INCOMPLETE_UNDECLARED_PREFIX"}]
        stop = {"stop_date": next_day, "stop_op": "rights_analysis"}

    earned_micro = sum(row["earned_micro"] for row in daily)
    paid_micro = sum(row["paid_micro"] for row in daily)
    premature = max((row["premature_cash_error_micro"] for row in daily), default=0)
    return {
        "status": status, "issues": issues, **stop,
        "year": year, "model": model, "initial_date": calendar.start,
        "initial_nav_micro": initial.nav, "last_confirmed_date": boundary,
        "confirmed_days": len(daily), "confirmed_transitions": len(daily), "completed_year": completed,
        "account_at_boundary": deepcopy(before),
        "initial_open_count": len(initial.rights), "initial_open_micro": base._total(initial.rights),
        "earned_count": sum(row["earned_count"] for row in daily), "earned_micro": earned_micro,
        "earned_nav_bp": _bp(earned_micro, initial.nav),
        "paid_count": len(paid_dates), "paid_micro": paid_micro, "paid_cash_bp": _bp(paid_micro, initial.nav),
        "open_count_at_boundary": len(previous.rights), "open_micro_at_boundary": base._total(previous.rights),
        "zero_earned_count": sum(row["amount_micro"] == 0 and source == "EARNED" for row, source in history.values()),
        "zero_paid_count": sum(history[k][0]["amount_micro"] == 0 for k in paid_dates),
        "zero_open_count_at_boundary": sum(row["amount_micro"] == 0 for row in previous.rights.values()),
        "year_end_open_micro": base._total(previous.rights) if completed else UNKNOWN,
        "basis_error": base._basis(events, boundary, initial.nav),
        "double_income_error": {"nav_micro": paid_micro, "nav_bp": _bp(paid_micro, initial.nav),
                                "cash_micro": 0, "cash_bp": "0"},
        "premature_cash_error": {"max_day_micro": premature, "max_day_bp_of_initial_nav": _bp(premature, initial.nav),
                                 "positive_payment_days": sum(row["paid_micro"] > 0 for row in daily),
                                 "nav_micro": 0},
        "claims": _claim_availability(base._claim_rows(history, paid_dates, recorded_signals, boundary, calendar),
                                      boundary),
        "events": events, "days": daily, "valuation": valuation,
        "actual_payment_date": UNKNOWN, "actual_payment_amount_micro": UNKNOWN, "actual_spendability": UNKNOWN,
    }
