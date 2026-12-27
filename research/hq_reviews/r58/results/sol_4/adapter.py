"""Sol 4, оценка и исполнение собранного пакета в модели PLAN_CLOSE"""

from datetime import date
from decimal import Decimal, InvalidOperation

FEE_BP = 3
CENT_MICRO = 10_000
MODELS = ("H", "B", "M")


class MarketIssue(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(f"{key}: {reason}")
        self.status = status
        self.key = key
        self.reason = reason


def require(condition, key, reason):
    if not condition:
        raise MarketIssue("STOP", key, reason)


def iso_day(value, key):
    if not isinstance(value, str):
        raise MarketIssue("STOP", key, "INVALID_DATE")
    try:
        normalized = date.fromisoformat(value).isoformat()
    except ValueError as error:
        raise MarketIssue("STOP", key, "INVALID_DATE") from error
    require(normalized == value, key, "INVALID_DATE")
    return normalized


def usd_cents(value, key):
    try:
        require(isinstance(value, str), key, "INVALID_PRICE_FIELD")
        amount = Decimal(value)
    except InvalidOperation as error:
        raise MarketIssue("STOP", key, "INVALID_PRICE_FIELD") from error
    require(amount.is_finite() and amount > 0, key, "NONPOSITIVE_OR_NONFINITE_PRICE")
    numerator, denominator = amount.as_integer_ratio()
    cents, remainder = divmod(numerator * 100, denominator)
    require(not remainder, key, "NONINTEGER_CENTS")
    return cents


def close_cents(row, key):
    if row is None:
        raise MarketIssue("UNKNOWN", key, "SOURCE_MISSING")
    status = row.get("admissible")
    if status in ("STOP", "UNKNOWN"):
        reason = row.get("reason") or "CLOSE_NOT_ADMITTED"
        require(isinstance(reason, str), key, "INVALID_SOURCE_REASON")
        raise MarketIssue(status, key, reason)
    require(status == "OK", key, "INVALID_CLOSE_STATUS")
    require(
        row.get("source_rows") == "1"
        and row.get("unit") == "USD"
        and row.get("source_status") == "conditional_nominal_vendor_close"
        and str(row.get("cash_failure")).lower() == "false"
        and str(row.get("basis_failure")).lower() == "false",
        key, "CONTRADICTORY_CLOSE_EVIDENCE",
    )
    raw_factor = row.get("share_factor_from_anchor")
    require(isinstance(raw_factor, str), key, "INVALID_SHARE_FACTOR")
    try:
        factor = Decimal(raw_factor)
    except InvalidOperation as error:
        raise MarketIssue("STOP", key, "INVALID_SHARE_FACTOR") from error
    require(factor.is_finite() and factor == 1, key, "NONUNIT_SHARE_FACTOR")
    value = usd_cents(row.get("admissible_close_usd"), key)
    require(value == usd_cents(row.get("source_close_usd"), key), key, "CLOSE_VALUE_CONFLICT")
    return value


def mark_cents(row, key):
    if row is None:
        raise MarketIssue("UNKNOWN", key, "MARK_SOURCE_MISSING")
    admitted = row.get("nominal_mark_admitted")
    if admitted == "0":
        reason = row.get("mark_status") or "MARK_NOT_ADMITTED"
        require(isinstance(reason, str), key, "INVALID_SOURCE_REASON")
        raise MarketIssue("UNKNOWN", key, reason)
    require(admitted == "1" and row.get("admission") == "CONDITIONAL"
            and row.get("mark_status") == "conditional_nominal_close", key, "INVALID_MARK_STATUS")
    return usd_cents(row.get("mark_usd"), key)


def limits_for_mark(price):
    return price * 105 // 100, (price * 95 + 99) // 100


def dict_rows(value, key):
    require(isinstance(value, list) and all(isinstance(row, dict) for row in value),
            key, "EXPECTED_LIST_OF_OBJECTS")
    return value


def identifier(value, key):
    require(isinstance(value, str) and bool(value.strip()), key, "INVALID_SECURITY_ID")
    return value


def whole(value, key, *, minimum=None):
    if type(value) is not int or (minimum is not None and value < minimum):
        raise MarketIssue("STOP", key, "INVALID_INTEGER")
    return value


def frame(request):
    require(isinstance(request, dict) and request.get("op") == "close", "op", "EXPECTED_CLOSE")
    day = iso_day(request.get("date"), "date")
    signal = iso_day(request.get("signal"), "signal")
    model = request.get("model")
    require(model in MODELS and signal < day, "model/signal", "INVALID_MODEL_OR_SIGNAL")
    raw_days = request.get("days")
    if not isinstance(raw_days, list) or not raw_days:
        raise MarketIssue("STOP", "days", "EXPECTED_SESSION_CALENDAR")
    days = [iso_day(value, "days") for value in raw_days]
    require(days == sorted(set(days)) and day in days, "days", "INVALID_SESSION_CALENDAR")
    index = days.index(day)
    previous = days[index - 1] if index else signal
    require(signal <= previous and (signal in days[:index] or signal < days[0]),
            "signal", "OUT_OF_WINDOW_SIGNAL")
    return model, day, signal, days, index, previous


def queue_total(rows, name, previous):
    seen = set()
    total = 0
    schedule_field = "release" if name == "unsettled" else "planned"
    for row in dict_rows(rows, name):
        issue = identifier(row.get("security_id"), name)
        origin = iso_day(row.get("origin"), f"{name}/{issue}/origin")
        key = f"{name}/{origin}/{issue}"
        require(origin <= previous and (issue, origin) not in seen, key, "FUTURE_OR_DUPLICATE_QUEUE_KEY")
        seen.add((issue, origin))
        scheduled = row.get(schedule_field)
        if name != "unsettled" or scheduled not in (None, "UNKNOWN"):
            scheduled = iso_day(scheduled, key)
            require(scheduled > origin if name == "unsettled" else scheduled >= origin,
                    key, "INVALID_QUEUE_DATE")
        total += whole(row.get("amount_micro"), key, minimum=0)
    return total


def account_parts(account, model, previous):
    require(isinstance(account, dict) and account.get("model") == model and account.get("date") == previous,
            "account", "EXPECTED_PREVIOUS_CLOSE")
    stock, marks = account.get("stock"), account.get("marks_cents")
    if not isinstance(stock, dict) or not isinstance(marks, dict) or stock.keys() != marks.keys():
        raise MarketIssue("STOP", "account/marks_cents", "POSITION_MARK_KEYS_MISMATCH")
    equity = 0
    for issue, shares in stock.items():
        key = f"account/stock/{identifier(issue, 'account/stock')}"
        equity += whole(shares, key, minimum=1) * whole(marks[issue], key, minimum=1) * CENT_MICRO
    cash = whole(account.get("cash_micro"), "account/cash_micro", minimum=0)
    pending = queue_total(account.get("unsettled"), "unsettled", previous)
    rights = queue_total(account.get("rights"), "rights", previous)
    nav = whole(account.get("nav_micro"), "account/nav_micro", minimum=0)
    require(nav == cash + pending + rights + equity, "account/nav_micro", "ACCOUNT_BALANCE_MISMATCH")
    return stock, cash


def order_index(rows, stock, cash, first):
    rows = dict_rows(rows, "orders")
    require(first or not rows, "orders", "ORDERS_OUTSIDE_FIRST_SESSION")
    index = {}
    reserve = 0
    for row in rows:
        issue = identifier(row.get("security_id"), "orders")
        key = f"orders/{issue}"
        require(issue not in index, key, "DUPLICATE_ORDER")
        held = whole(row.get("held"), key, minimum=0)
        change = whole(row.get("change"), key)
        limit = whole(row.get("limit_cents"), key, minimum=1)
        required_exit = row.get("required_exit")
        require(held == stock.get(issue, 0), key, "ORDER_HOLDING_MISMATCH")
        require(change != 0 and held + change >= 0, key, "ZERO_ORDER_OR_SELL_ABOVE_HOLDING")
        require(type(required_exit) is bool and (not required_exit or change < 0), key,
                "INVALID_REQUIRED_EXIT")
        if change > 0:
            reserve += (CENT_MICRO + FEE_BP) * change * limit
        index[issue] = row
    require(reserve <= cash, "orders/reserve_micro", "INSUFFICIENT_SIGNAL_CASH")
    return index


def quote_index(rows, source, signal, day):
    indexed = {}
    for row in dict_rows(rows, source):
        issue = identifier(row.get("security_id"), source)
        key = f"{source}/{signal}/{day}/{issue}"
        require(row.get("date") == day and row.get("signal") == signal, key, "CROSS_DATE_SOURCE_ROW")
        require(issue not in indexed, key, "DUPLICATE_SOURCE_ROW")
        indexed[issue] = row
    return indexed


def settlement_row(rows, day):
    rows = dict_rows(rows, "settlement")
    require(len(rows) <= 1, f"settlement/{day}", "DUPLICATE_SOURCE_ROW")
    if rows:
        require(rows[0].get("sale_date") == day, f"settlement/{day}", "CROSS_DATE_SOURCE_ROW")
        return rows[0]
    return None


def sale_release(row, day, days, index):
    key = f"settlement/{day}"
    if row is None:
        raise MarketIssue("UNKNOWN", key, "SETTLEMENT_SOURCE_MISSING")
    settle, release = row.get("settlement_t_plus_2"), row.get("first_open_strictly_after")
    if settle in (None, "", "UNKNOWN") or release in (None, "", "UNKNOWN"):
        raise MarketIssue("UNKNOWN", key, "T_PLUS_2_RELEASE_UNKNOWN")
    settle, release = iso_day(settle, key), iso_day(release, key)
    require(index + 3 < len(days) and (settle, release) == (days[index + 2], days[index + 3]),
            key, "T_PLUS_2_CALENDAR_CONFLICT")
    return release


def session_prices(rows, required, source, signal, day):
    known, diagnostics = {}, []
    for issue in sorted(rows.keys() | required):
        try:
            known[issue] = close_cents(rows.get(issue), f"{source}/{signal}/{day}/{issue}")
        except MarketIssue as error:
            if issue in required or error.status != "UNKNOWN":
                raise
            diagnostics.append({"key": error.key, "reason": error.reason})
    return known, diagnostics


def close(request):
    model, day, signal, days, index, previous = frame(request)
    stock, cash = account_parts(request.get("account"), model, previous)
    first = previous == signal
    orders = order_index(request.get("orders"), stock, cash, first)
    closes = quote_index(request.get("closes", []), "closes", signal, day)
    execution = quote_index(request.get("execution", []), "execution", signal, day)
    require(first or not execution, "execution", "EXECUTION_ROWS_OUTSIDE_FIRST_SESSION")
    settlement = settlement_row(request.get("settlement", []), day)

    relevant = stock.keys() | orders.keys()
    marks, mark_diagnostics = session_prices(closes, relevant, "closes", signal, day)
    quotes, quote_diagnostics = session_prices(execution, orders.keys(), "execution", signal, day)
    for issue in sorted(marks.keys() & quotes.keys()):
        require(marks[issue] == quotes[issue], f"execution/{signal}/{day}/{issue}", "EXECUTION_CLOSE_CONFLICT")
    fills = []
    for issue, order in sorted(orders.items()):
        price = quotes[issue]
        change, limit = order["change"], order["limit_cents"]
        accepted = price <= limit if change > 0 else price >= limit
        filled = change if accepted else 0
        release = sale_release(settlement, day, days, index) if filled < 0 else None
        fills.append({
            "security_id": issue, "change": change, "filled": filled, "price_cents": price,
            "fee_micro": FEE_BP * abs(filled) * price, "required_exit": order["required_exit"],
            "release": release,
        })
    return {
        "status": "OK", "prices_cents": {issue: marks[issue] for issue in sorted(relevant)},
        "fills": fills, "diagnostics": mark_diagnostics + quote_diagnostics,
        "real_execution": "UNKNOWN", "observed_slippage": "UNKNOWN", "actual_cash_available": "UNKNOWN",
    }


def process(request):
    """Вычисляет условные результаты закрытия без изменения входного счета"""
    try:
        return close(request)
    except MarketIssue as error:
        return {"status": error.status, "issues": [{"key": error.key, "reason": error.reason}]}
