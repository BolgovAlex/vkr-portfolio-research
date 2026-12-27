"""Условное закрытие вымышленной книги, перенесенное из R81 Sol 4"""

from bisect import bisect_right
from datetime import date
from typing import TypedDict


OUTSIDE = "OUTSIDE"
FIELDS = {"year", "date", "trading", "settlement", "signal"}
FLAGS = ("trading", "settlement", "signal")


class CalendarScope(TypedDict):
    year: str
    first_day: str
    last_day: str
    days: tuple[str, ...]
    trading: tuple[str, ...]
    settlement: tuple[str, ...]
    signals: tuple[str, ...]
    by_day: dict[str, dict[str, str]]


class SaleTimeline(TypedDict):
    settlement_date: str
    release: str
    elapsed_days: int | None
    elapsed_sessions: int | None
    lower_bound_days: int
    lower_bound_sessions: int


def iso_day(value):
    if not isinstance(value, str):
        raise ValueError("Дата должна быть строкой YYYY-MM-DD")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as error:
        raise ValueError("Дата должна иметь формат YYYY-MM-DD") from error
    if value != parsed.isoformat():
        raise ValueError("Дата должна иметь формат YYYY-MM-DD")
    return parsed


def calendar_index(year: str, rows: list) -> CalendarScope:
    if not isinstance(year, str) or len(year) != 4 or not year.isascii() or not year.isdigit() or int(year) < 2:
        raise ValueError("Год старта должен быть четырехзначной строкой")
    anchor = date(int(year)-1, 12, 31)
    if not isinstance(rows, list) or not rows:
        raise ValueError("Нет календаря данного старта")
    by_day = {}
    trading, settlement, signals = [], [], []
    previous = None
    for row in rows:
        if not isinstance(row, dict) or set(row) != FIELDS or row["year"] != year or any(row[name] not in ("0", "1") for name in FLAGS):
            raise ValueError("Неверная схема или год календарной строки")
        day = row["date"]
        parsed = iso_day(day)
        if (previous is None and parsed != anchor) or (previous is not None and (parsed - previous).days != 1) or parsed.year > int(year):
            raise ValueError(f"Календарь пропущен, повторен или выходит за старт {day}")
        if row["signal"] == "1" and row["trading"] != "1":
            raise ValueError(f"Сигнал вне торговой сессии {day}")
        by_day[day] = dict(row)
        if row["trading"] == "1":
            trading.append(day)
        if row["settlement"] == "1":
            settlement.append(day)
        if row["signal"] == "1":
            signals.append(day)
        previous = parsed
    if previous != date(int(year), 12, 31):
        raise ValueError("Календарь не доведен до конца года")
    first = anchor.isoformat()
    if not trading or not signals or trading[0] != first or signals[0] != first:
        raise ValueError("В календаре нет начального торгового закрытия и первого сигнала")
    return {"year": year, "first_day": first, "last_day": next(reversed(by_day)), "days": tuple(by_day),
            "trading": tuple(trading), "settlement": tuple(settlement), "signals": tuple(signals), "by_day": by_day}


def sale_timeline(scope: CalendarScope, day: str) -> SaleTimeline:
    """Второй расчетный день и первое открытие строго после него"""
    trading, settlement = scope["trading"], scope["settlement"]
    if day not in trading or day == scope["first_day"]:
        raise ValueError(f"Продажа вне календаря переходов {day}")
    trade_index = bisect_right(trading, day) - 1
    settlement_after = bisect_right(settlement, day)
    available_settlement_days = len(settlement) - settlement_after
    missing_settlement_days = max(0, 2 - available_settlement_days)
    settle = settlement[settlement_after + 1] if not missing_settlement_days else OUTSIDE
    if settle != OUTSIDE:
        release_index = bisect_right(trading, settle)
        if release_index < len(trading):
            release = trading[release_index]
            days = (iso_day(release) - iso_day(day)).days
            sessions = release_index - trade_index
            return {"settlement_date": settle, "release": release, "elapsed_days": days, "elapsed_sessions": sessions,
                    "lower_bound_days": days, "lower_bound_sessions": sessions}
    days = (iso_day(scope["last_day"]) - iso_day(day)).days + missing_settlement_days + 1
    sessions = len(trading) - trade_index
    return {"settlement_date": settle, "release": OUTSIDE, "elapsed_days": None, "elapsed_sessions": None,
            "lower_bound_days": days, "lower_bound_sessions": sessions}


MODELS = ("H", "B", "M")
CENT_MICRO = 10_000
FEE_BP = 3
START_MICRO = 100_000 * 1_000_000
REQUEST_FIELDS = {"op", "model", "year", "signal", "date", "synthetic", "account", "calendar", "orders", "prices_cents"}


class CloseIssue(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(reason)
        self.status = status
        self.key = key


def require(condition, key, reason):
    if not condition:
        raise CloseIssue("STOP", key, reason)


def present(record, field, key):
    value = record.get(field)
    if value is None or value == "UNKNOWN":
        raise CloseIssue("UNKNOWN", key, f"MISSING_{field.upper()}")
    return value


def whole(value, key, minimum=None):
    require(type(value) is int and (minimum is None or value >= minimum), key, "INVALID_INTEGER")
    return value


def identifier(value, key):
    require(isinstance(value, str) and bool(value) and value == value.strip(), key, "INVALID_SECURITY_ID")
    # Выданные вымышленные выпуски и отдельные тестовые коды
    fictional = (
        value.startswith("CUSIP.ZZ") and len(value) == 15 and value[8:].isascii() and value[8:].isdigit()
    ) or (value.startswith("SYN.") and len(value) > 4)
    require(fictional, key, "SYNTHETIC_SECURITY_REQUIRED")
    return value


def date_field(value, key):
    try:
        return iso_day(value).isoformat()
    except ValueError as error:
        raise CloseIssue("STOP", key, "INVALID_DATE") from error


def frame(request):
    model, year = request["model"], request["year"]
    require(model in MODELS, "model", "INVALID_MODEL")
    signal = date_field(request["signal"], "signal")
    day = date_field(request["date"], "date")
    try:
        scope = calendar_index(year, request["calendar"])
    except ValueError as error:
        raise CloseIssue("STOP", "calendar", str(error)) from error
    trading = scope["trading"]
    require(day in trading and day != scope["first_day"], "date", "DATE_OUTSIDE_TRANSITIONS")
    prior_signals = [value for value in scope["signals"] if value < day]
    require(prior_signals and signal == prior_signals[-1], "signal", "STALE_OR_FUTURE_SIGNAL")
    previous = trading[trading.index(day) - 1]
    return model, day, signal, previous, scope


def queue_total(rows, name, previous, scope):
    require(isinstance(rows, list), f"account/{name}", "EXPECTED_QUEUE")
    seen = set()
    total = 0
    scheduled_field = "release" if name == "unsettled" else "planned"
    for index, row in enumerate(rows):
        key = f"account/{name}/{index}"
        require(isinstance(row, dict), key, "EXPECTED_QUEUE_ROW")
        issue = identifier(row.get("security_id"), key)
        origin = date_field(row.get("origin"), key)
        require(origin in scope["trading"] and origin <= previous and (issue, origin) not in seen,
                key, "FUTURE_OUTSIDE_OR_DUPLICATE_ORIGIN")
        seen.add((issue, origin))
        scheduled = present(row, scheduled_field, key)
        if scheduled != OUTSIDE:
            day = date_field(scheduled, key)
            if name == "unsettled":
                require(day in scope["trading"] and day > origin, key, "INVALID_RELEASE_DAY")
            else:
                require(day in scope["by_day"] and day >= origin, key, "INVALID_PLANNED_DAY")
        total += whole(present(row, "amount_micro", key), key, 0)
    return total


def account_parts(account, model, previous, scope):
    require(isinstance(account, dict) and account.get("model") == model and account.get("date") == previous,
            "account", "EXPECTED_PREVIOUS_CLOSE_OF_OWN_BOOK")
    stock = present(account, "stock", "account/stock")
    marks = present(account, "marks_cents", "account/marks_cents")
    require(isinstance(stock, dict) and isinstance(marks, dict) and stock.keys() == marks.keys(),
            "account/marks_cents", "POSITION_MARK_KEYS_MISMATCH")
    equity = 0
    for issue, shares in stock.items():
        key = f"account/stock/{identifier(issue, 'account/stock')}"
        equity += CENT_MICRO * whole(shares, key, 1) * whole(marks[issue], key, 1)
    cash = whole(present(account, "cash_micro", "account/cash_micro"), "account/cash_micro", 0)
    nav = whole(present(account, "nav_micro", "account/nav_micro"), "account/nav_micro", 0)
    unsettled = present(account, "unsettled", "account/unsettled")
    rights = present(account, "rights", "account/rights")
    pending = queue_total(unsettled, "unsettled", previous, scope)
    claims = queue_total(rights, "rights", previous, scope)
    require(nav == cash + equity + pending + claims, "account/nav_micro", "ACCOUNT_BALANCE_MISMATCH")
    if previous == scope["first_day"]:
        require(cash == nav == START_MICRO and not (stock or unsettled or rights), "account", "INVALID_INITIAL_ACCOUNT")
    return stock, cash


def order_index(rows, stock, cash, first):
    require(isinstance(rows, list), "orders", "EXPECTED_ORDER_LIST")
    require(first or not rows, "orders", "ORDERS_OUTSIDE_FIRST_SESSION")
    orders = {}
    reserve = 0
    for index, row in enumerate(rows):
        key = f"orders/{index}"
        require(isinstance(row, dict), key, "EXPECTED_ORDER_ROW")
        issue = identifier(row.get("security_id"), key)
        key = f"orders/{issue}"
        require(issue not in orders, key, "DUPLICATE_ORDER")
        held = whole(present(row, "held", key), key, 0)
        change = whole(present(row, "change", key), key)
        limit = whole(present(row, "limit_cents", key), key, 1)
        required_exit = row.get("required_exit")
        require(type(required_exit) is bool and (not required_exit or change < 0), key, "INVALID_REQUIRED_EXIT")
        require(held == stock.get(issue, 0), key, "ORDER_HOLDING_MISMATCH")
        require(change != 0 and held + change >= 0, key, "ZERO_ORDER_OR_SELL_ABOVE_HOLDING")
        if change > 0:
            reserve += (CENT_MICRO + FEE_BP) * change * limit
        orders[issue] = row
    require(reserve <= cash, "orders/reserve_micro", "INSUFFICIENT_SIGNAL_CASH")
    return orders


def close(request):
    model, day, signal, previous, scope = frame(request)
    stock, cash = account_parts(request["account"], model, previous, scope)
    orders = order_index(request["orders"], stock, cash, previous == signal)
    prices = request["prices_cents"]
    require(isinstance(prices, dict), "prices_cents", "EXPECTED_CURRENT_PRICE_MAP")
    for issue in prices:
        identifier(issue, "prices_cents")
    supplied = {}
    for issue in sorted(stock.keys() | orders.keys()):
        key = f"prices_cents/{issue}"
        value = prices.get(issue)
        if value is None or value == "UNKNOWN":
            raise CloseIssue("UNKNOWN", key, "CLOSE_PRICE_MISSING")
        supplied[issue] = whole(value, key, 1)
    fills = []
    for issue, order in sorted(orders.items()):
        change, limit = order["change"], order["limit_cents"]
        price = supplied[issue]
        passes = price <= limit if change > 0 else price >= limit
        filled = change if passes else 0
        release = sale_timeline(scope, day)["release"] if filled < 0 else None
        fills.append({"security_id": issue, "change": change, "filled": filled, "price_cents": price,
                      "fee_micro": FEE_BP * abs(filled) * price, "required_exit": order["required_exit"],
                      "release": release})
    return {"status": "OK", "prices_cents": supplied, "fills": fills}


def process(request, work=None):
    """Обрабатывает одно закрытие на явно искусственном входе"""
    try:
        require(isinstance(request, dict) and request.get("op") == "close", "op", "EXPECTED_CLOSE")
        require(request.get("synthetic") is True, "synthetic", "SYNTHETIC_INPUT_REQUIRED")
        unexpected = request.keys() - REQUEST_FIELDS
        require(not unexpected, min(unexpected, default="request"), "UNEXPECTED_REQUEST_FIELD")
        for field in sorted(REQUEST_FIELDS):
            present(request, field, field)
        return close(request)
    except CloseIssue as error:
        return {"status": error.status, "issues": [{"key": error.key, "reason": str(error)}]}
