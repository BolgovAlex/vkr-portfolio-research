"""Проводка одних суток по цене исполнения P и отметке закрытия C"""

from r97_sol_2_checks import SYNTHETIC_IDS, check_close, ledger, r83


# Чистые проверки формата счета и календаря из R82, закрепленные адаптером R83
Blocked, Calendar = ledger.Blocked, ledger.Calendar
CENT, MODELS, YEARS = ledger.CENT, ledger.MODELS, ledger.YEARS
need, field, iso_day = ledger.need, ledger.field, ledger.iso_day
unpack_account, upstream = ledger.unpack_account, ledger.upstream
check_orders, check_actions, total_money = ledger.check_orders, ledger.check_actions, ledger.total_money


def advance(request):
    model = field(request, "model", "request")
    need(model in MODELS, "model", "Неизвестная книга")
    year = field(request, "year", "request")
    need(year in YEARS, "year", "Запрос вне двух стартов R82")
    when = iso_day(field(request, "date", "request"), "date")
    signal = iso_day(field(request, "signal", "request"), "signal")
    calendar = Calendar(year, field(request, "calendar", "request"))
    need(next(reversed(calendar.flags)) == f"{year}-12-31"
         and len(calendar.trading) == 253 and len(calendar.signals) == 12,
         f"calendar/{year}", "Неполный календарь старта", "UNKNOWN")
    need(when in calendar.trading[1:], "date", "День вне календаря переходов своего старта")
    need(signal == calendar.owner(when), "signal", "День относится к другому сигнальному окну")
    previous, cash, stock, marks, pending, old, prior_nav, posted_before = unpack_account(
        field(request, "account", "request"), model, calendar,
    )
    need(calendar.trading[calendar.trading.index(when) - 1] == previous, "account/date",
         "Требуется предыдущее торговое закрытие")

    close = upstream(field(request, "close", "request"), "close")
    actions = upstream(field(request, "actions", "request"), "actions")
    reserve = field(request, "reserve_micro", "request")
    orders = check_orders(field(request, "orders", "request"), reserve, stock, signal, previous, cash - posted_before)
    prices, fills = check_close(close, stock, orders, when, calendar)
    rights, earned, paid, posted = check_actions(actions, old, stock, when, calendar)

    released = sum(record["amount_micro"] for record in pending.values() if record["release"] == when)
    unsettled = {key: record for key, record in pending.items() if record["release"] != when}
    quantities = dict(stock)
    buy_micro = sale_micro = fees_micro = slip_micro = 0
    for security, fill in fills.items():
        q, price, fee = fill["filled"], fill["price_cents"], fill["fee_micro"]
        nominal = abs(q) * price * CENT
        remaining = quantities.get(security, 0) + q
        if remaining:
            quantities[security] = remaining
        else:
            quantities.pop(security, None)
        if q > 0:
            buy_micro += nominal + fee
        elif q < 0:
            sale_micro += nominal - fee
            unsettled[security, when] = {
                "security_id": security, "origin": when, "release": fill["release"], "amount_micro": nominal - fee,
            }
        fees_micro += fee
        slip_micro += q * (price - prices[security]) * CENT

    open_cash = cash + released
    need(buy_micro <= reserve and buy_micro <= open_cash, "close/cash", "Покупки превысили резерв или свободную кассу")
    close_cash = open_cash - buy_micro + paid
    equity = sum(q * prices[security] * CENT for security, q in quantities.items())
    nav = close_cash + total_money(unsettled) + total_money(rights) + equity
    movement = sum(q * (prices[security] - marks[security]) * CENT for security, q in stock.items())
    need(nav == prior_nav + movement + earned - fees_micro - slip_micro, "account/nav_micro",
         "Изменение NAV не сходится с переоценкой, правами, комиссией и ценовым расходом")
    account = {
        "model": model, "date": when, "cash_micro": close_cash,
        "unsettled": [unsettled[key] for key in sorted(unsettled)],
        "rights": [rights[key] for key in sorted(rights)],
        "stock": {key: quantities[key] for key in sorted(quantities)},
        "marks_cents": {key: prices[key] for key in sorted(quantities)}, "nav_micro": nav,
    }
    decision_account = None
    if when in calendar.signals:
        at_signal = rights | posted
        decision_account = account | {
            "cash_micro": close_cash - paid,
            "rights": [at_signal[key] for key in sorted(at_signal)],
        }
    if posted:
        # Эти суммы уже учтены в кассе закрытия и разблокируются на следующем открытии.
        account["paid_at_close"] = [posted[key] for key in sorted(posted)]
    return {
        "status": "OK", "account": account, "decision_account": decision_account,
        "released_micro": released, "fees_micro": fees_micro, "slip_micro": slip_micro,
        "failed_exits": sorted(key for key, order in orders.items() if order["required_exit"] and key in quantities),
        "decomposition": {
            "previous_nav_micro": prior_nav, "price_move_micro": movement,
            "earned_micro": earned, "paid_micro": paid,
            "cash_open_micro": open_cash, "dividends_available_at_open_micro": posted_before,
            "buy_with_fee_micro": buy_micro, "sale_to_settlement_micro": sale_micro,
        },
    }


def process(request):
    """Принять проверенные внешние свидетельства и вернуть собственное закрытие"""
    if not isinstance(request, dict) or request.get("op") != "day":
        return r83._stop("op", "Ожидается day")
    if request.get("synthetic") is not True:
        return r83._stop("synthetic", "Дневной счет разрешен только на искусственном входе")
    for code, scope in r83._codes(request):
        if not isinstance(code, str) or code not in SYNTHETIC_IDS:
            return r83._stop(f"{scope}/security_id", "Код выпуска вне вымышленной сетки R93")
    try:
        return advance(request)
    except Blocked as error:
        return {"status": error.status, "issues": [{"key": error.key, "reason": error.reason}]}
