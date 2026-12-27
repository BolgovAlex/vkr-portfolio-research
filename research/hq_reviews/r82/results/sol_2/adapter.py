"""Переход вымышленного счета R82, перенесенный из R81 Sol 2."""

from bisect import bisect_left, bisect_right
from datetime import date


CENT = 10_000
FEE_BP = 3
START_NAV = 100_000_000_000
MODELS = ("H", "B", "M")
YEARS = ("2019", "2021")
OUTSIDE = "OUTSIDE"


class Blocked(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(f"{status} {key}: {reason}")
        self.status, self.key, self.reason = status, key, reason


def need(condition, key, reason, status="STOP"):
    if not condition:
        raise Blocked(status, key, reason)


def field(record, name, scope):
    key = f"{scope}/{name}"
    need(name in record, key, "Отсутствует обязательное поле", "UNKNOWN")
    return record[name]


def obj(value, key):
    need(value is not None, key, "Объект отсутствует", "UNKNOWN")
    need(isinstance(value, dict), key, "Ожидается объект")
    return value


def sequence(value, key):
    need(value is not None, key, "Список отсутствует", "UNKNOWN")
    need(isinstance(value, list), key, "Ожидается список")
    return value


def integer(value, key, low=None):
    need(value is not None, key, "Значение отсутствует", "UNKNOWN")
    need(type(value) is int and (low is None or value >= low), key, "Недопустимое целое значение")
    return value


def identifier(value, key):
    need(isinstance(value, str) and bool(value.strip()), key, "Недопустимый ключ")
    suffix = value.removeprefix("CUSIP.ZZ")
    reserved = (
        (value.startswith("CUSIP.ZZ") and len(suffix) == 7 and suffix.isascii() and suffix.isdecimal())
        or (value.startswith("SYNTHETIC_") and len(value) > len("SYNTHETIC_"))
        or (value.startswith("SYN.") and len(value) > len("SYN."))
    )
    need(reserved, key, "Код выпуска вне пространства вымышленных ключей")
    return value


def iso_day(value, key):
    need(value is not None, key, "Дата отсутствует", "UNKNOWN")
    try:
        converted = date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise Blocked("STOP", key, "Недопустимая дата") from exc
    need(converted.isoformat() == value, key, "Недопустимый формат даты")
    return value


class Calendar:
    """Известные даты одного старта, независимо от дневного состояния."""

    def __init__(self, year, rows):
        need(isinstance(year, str) and len(year) == 4 and year.isascii() and year.isdecimal(),
             "year", "Ожидается строка года")
        need(int(year) > 1, "year", "Недопустимый год старта")
        self.start = f"{int(year) - 1:04d}-12-31"
        self.flags = {}
        previous = None
        for raw in sequence(rows, "calendar"):
            row = obj(raw, "calendar")
            when = iso_day(field(row, "date", "calendar"), "calendar/date")
            key = f"calendar/{year}/{when}"
            need(field(row, "year", key) == year and (when == self.start or when[:4] == year),
                 key, "Календарь относится к другому старту")
            need(when not in self.flags and (previous is None or previous < when), key,
                 "Повтор или перестановка календарной даты")
            if previous is not None:
                need((date.fromisoformat(when) - date.fromisoformat(previous)).days == 1, key,
                     "Пропуск календарного дня", "UNKNOWN")
            flags = tuple(field(row, name, key) for name in ("trading", "settlement", "signal"))
            need(all(flag in ("0", "1") for flag in flags), key, "Недопустимый календарный признак")
            need(flags[2] == "0" or flags[0] == "1", key, "Сигнал вне торговой сессии")
            self.flags[when] = flags
            previous = when

        need(bool(self.flags) and next(iter(self.flags)) == self.start, f"calendar/{year}/{self.start}",
             "Нет начальной оценки своего старта", "UNKNOWN")
        self.trading = tuple(when for when, flags in self.flags.items() if flags[0] == "1")
        self.settling = tuple(when for when, flags in self.flags.items() if flags[1] == "1")
        self.signals = tuple(when for when, flags in self.flags.items() if flags[2] == "1")
        need(self.trading and self.signals and self.trading[0] == self.signals[0] == self.start,
             "calendar", "Начальная оценка должна быть торговой датой и сигналом")

    def owner(self, when):
        index = bisect_left(self.signals, when)
        return self.signals[index - 1] if index else None

    def sale_dates(self, when):
        index = bisect_right(self.settling, when) + 1
        if index >= len(self.settling):
            return OUTSIDE, OUTSIDE
        due = self.settling[index]
        index = bisect_right(self.trading, due)
        return due, self.trading[index] if index < len(self.trading) else OUTSIDE

    def planned_close(self, planned):
        if planned == OUTSIDE:
            return OUTSIDE
        index = bisect_left(self.trading, planned)
        return self.trading[index] if index < len(self.trading) else OUTSIDE


def rows_by_security(rows, scope):
    result = {}
    for value in sequence(rows, scope):
        row = obj(value, scope)
        security = identifier(field(row, "security_id", scope), f"{scope}/security_id")
        need(security not in result, f"{scope}/{security}", "Повтор строки выпуска")
        result[security] = row
    return result


def money_rows(rows, scope, term, latest, calendar):
    result = {}
    for raw in sequence(rows, scope):
        row = obj(raw, scope)
        security = identifier(field(row, "security_id", scope), scope)
        origin = iso_day(field(row, "origin", scope), scope)
        key = (security, origin)
        key_text = f"{scope}/{security}/{origin}"
        need(key not in result, key_text, "Повтор денежной записи")
        need(origin in calendar.trading and calendar.start < origin <= latest, key_text,
             "Дата возникновения вне допустимой сессии старта")
        due = field(row, term, key_text)
        if due != OUTSIDE:
            due = iso_day(due, f"{key_text}/{term}")
            need(due in calendar.flags, f"{key_text}/{term}", "Срок за границей должен иметь метку OUTSIDE")
        if term == "planned":
            need(due == OUTSIDE or due >= origin, key_text, "Срок раньше начисления")
        else:
            need(due == calendar.sale_dates(origin)[1], key_text, "Освобождение выручки расходится с T+2")
        minimum = 0 if term == "planned" else 1
        amount = integer(field(row, "amount_micro", key_text), f"{key_text}/amount_micro", minimum)
        result[key] = {"security_id": security, "origin": origin, term: due, "amount_micro": amount}
    return result


def total_money(rows):
    return sum(row["amount_micro"] for row in rows.values())


def unpack_account(account, model, calendar):
    account = obj(account, "account")
    need(field(account, "model", "account") == model, "account/model", "Несовпадение книги")
    previous = iso_day(field(account, "date", "account"), "account/date")
    need(previous in calendar.trading, "account/date", "Входящее закрытие отсутствует в календаре", "UNKNOWN")
    cash = integer(field(account, "cash_micro", "account"), "account/cash_micro", 0)
    stock = obj(field(account, "stock", "account"), "account/stock")
    marks = obj(field(account, "marks_cents", "account"), "account/marks_cents")
    missing, extra = stock.keys() - marks.keys(), marks.keys() - stock.keys()
    if missing:
        raise Blocked("UNKNOWN", f"account/marks_cents/{min(missing)}", "Отсутствует отметка позиции")
    if extra:
        raise Blocked("STOP", f"account/marks_cents/{min(extra)}", "Отметка без входящей позиции")
    equity = 0
    for security, qty in stock.items():
        key = identifier(security, "account/stock")
        equity += integer(qty, f"account/stock/{key}", 1) * integer(marks[key], f"account/marks_cents/{key}", 1) * CENT
    pending = money_rows(field(account, "unsettled", "account"), "account/unsettled", "release", previous, calendar)
    rights = money_rows(field(account, "rights", "account"), "account/rights", "planned", previous, calendar)
    for (security, origin), record in pending.items():
        released = record["release"]
        need(released == OUTSIDE or released > previous, f"account/unsettled/{security}/{origin}",
             "Выручка уже должна быть свободной")
    for (security, origin), record in rights.items():
        payable = calendar.planned_close(record["planned"])
        need(payable == OUTSIDE or payable > previous, f"account/rights/{security}/{origin}",
             "Право уже должно быть погашено")
    nav = integer(field(account, "nav_micro", "account"), "account/nav_micro", 0)
    need(nav == cash + total_money(pending) + total_money(rights) + equity, "account/nav_micro",
         "Входящий NAV не сходится по четырем компонентам")
    posted = money_rows(account.get("paid_at_close", []), "account/paid_at_close", "planned", previous, calendar)
    for (security, origin), record in posted.items():
        key = f"account/paid_at_close/{security}/{origin}"
        need((security, origin) not in rights and calendar.planned_close(record["planned"]) == previous,
             key, "Платеж не относится к входящему закрытию или повторяет открытое право")
    need(total_money(posted) <= cash, "account/paid_at_close", "Выплаты закрытия превышают учтенную кассу")
    if previous == calendar.start:
        need(cash == START_NAV and not (stock or pending or rights or posted), "account",
             "На старте нужны 100 000 USD и нулевые остатки")
    return previous, cash, stock, marks, pending, rights, nav, total_money(posted)


def upstream(value, component):
    reply = obj(value, component)
    status = field(reply, "status", component)
    if status in ("STOP", "UNKNOWN"):
        issues = reply.get("issues")
        if isinstance(issues, list) and issues and isinstance(issues[0], dict):
            issue = issues[0]
            key, reason = issue.get("key"), issue.get("reason")
            if isinstance(key, str) and key and isinstance(reason, str) and reason:
                raise Blocked(status, f"{component}/{key}", reason)
        raise Blocked(status, component, "Пакет источника не завершился успешно")
    need(status == "OK", f"{component}/status", "Недопустимый статус источника")
    return reply


def check_orders(rows, reserve, held, signal, previous, cash):
    orders = rows_by_security(rows, "orders")
    need(not orders or signal == previous, "orders/signal", "Подачи допустимы только после закрытия сигнала")
    reserve_limit = 0
    for security, order in orders.items():
        key = f"orders/{security}"
        quantity = integer(field(order, "held", key), f"{key}/held", 0)
        change = integer(field(order, "change", key), f"{key}/change")
        limit = integer(field(order, "limit_cents", key), f"{key}/limit_cents", 1)
        required = field(order, "required_exit", key)
        need(quantity == held.get(security, 0) and change != 0 and quantity + change >= 0,
             key, "Подача противоречит входящей позиции")
        need(type(required) is bool and (not required or change == -quantity),
             key, "Обязательный выход должен покрывать всю входящую позицию")
        reserve_limit += max(change, 0) * limit * (CENT + FEE_BP)
    need(integer(reserve, "reserve_micro", 0) == reserve_limit, "reserve_micro", "Резерв расходится с подачами")
    need(reserve_limit <= cash, "reserve_micro", "Лимитный резерв покупок превышает кассу сигнала")
    return orders


def check_close(close, stock, orders, when, calendar):
    prices = obj(field(close, "prices_cents", "close"), "close/prices_cents")
    needed = stock.keys() | orders.keys()
    missing, extra = needed - prices.keys(), prices.keys() - needed
    if missing:
        raise Blocked("UNKNOWN", f"close/prices_cents/{min(missing)}", "Отсутствует требуемая цена")
    if extra:
        raise Blocked("STOP", f"close/prices_cents/{min(extra)}", "Цена вне позиций и подач")
    for security, price in prices.items():
        integer(price, f"close/prices_cents/{security}", 1)
    fills = rows_by_security(field(close, "fills", "close"), "close/fills")
    missing, extra = orders.keys() - fills.keys(), fills.keys() - orders.keys()
    if missing:
        raise Blocked("STOP", f"close/fills/{min(missing)}", "Заявка отсутствует среди исполнений и отказов")
    if extra:
        raise Blocked("STOP", f"close/fills/{min(extra)}", "Исполнение без исходной подачи")
    for security, fill in fills.items():
        key = f"close/fills/{security}"
        order = orders[security]
        change = integer(field(fill, "change", key), f"{key}/change")
        filled = integer(field(fill, "filled", key), f"{key}/filled")
        price = integer(field(fill, "price_cents", key), f"{key}/price_cents", 1)
        fee = integer(field(fill, "fee_micro", key), f"{key}/fee_micro", 0)
        need(change == order["change"] and field(fill, "required_exit", key) is order["required_exit"]
             and price == prices[security], key, "Поля исполнения расходятся с подачей или ценой")
        expected = change if (price - order["limit_cents"]) * change <= 0 else 0
        need(filled == expected, f"{key}/filled", "Исполнение или отказ противоречит цене и лимиту")
        need(fee == FEE_BP * abs(filled) * price, f"{key}/fee_micro", "Комиссия расходится с исполнением")
        release = field(fill, "release", key)
        if filled < 0:
            need(release is not None, f"{key}/release", "Нет срока выручки", "UNKNOWN")
            need(release == calendar.sale_dates(when)[1], f"{key}/release", "Срок выручки расходится с календарем T+2")
        else:
            need(release is None, f"{key}/release", "Дата выручки без продажи")
    return prices, fills


def check_actions(actions, old, stock, when, calendar):
    rows = {
        label: money_rows(field(actions, label, "actions"), f"actions/{label}", "planned", when, calendar)
        for label in ("earned", "paid", "rights")
    }
    grants, paid, remaining = (rows[label] for label in ("earned", "paid", "rights"))
    for security, origin in grants:
        key = f"actions/earned/{security}/{origin}"
        need(origin == when and (security, origin) not in old and security in stock,
             key, "Новое право требует текущую дату и входящую позицию")
    pool = old | grants
    due = {key: record for key, record in pool.items() if calendar.planned_close(record["planned"]) == when}
    if paid != due:
        security, origin = min(key for key in paid.keys() | due.keys() if paid.get(key) != due.get(key))
        raise Blocked("STOP", f"actions/paid/{security}/{origin}", "Поток выплат расходится с PLAN_CLOSE")
    expected = {key: record for key, record in pool.items() if key not in due}
    if remaining != expected:
        security, origin = min(
            key for key in remaining.keys() | expected.keys() if remaining.get(key) != expected.get(key)
        )
        raise Blocked("STOP", f"actions/rights/{security}/{origin}", "Нарушена история открытых прав")
    earned_micro, paid_micro = total_money(grants), total_money(paid)
    need(earned_micro == integer(field(actions, "earned_micro", "actions"), "actions/earned_micro", 0),
         "actions/earned_micro", "Сумма начислений расходится со строками")
    need(paid_micro == integer(field(actions, "paid_micro", "actions"), "actions/paid_micro", 0),
         "actions/paid_micro", "Сумма выплат расходится со строками")
    return remaining, earned_micro, paid_micro, paid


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
    buy_micro = sale_micro = fees_micro = 0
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

    open_cash = cash + released
    need(buy_micro <= reserve and buy_micro <= open_cash, "close/cash", "Покупки превысили резерв или свободную кассу")
    close_cash = open_cash - buy_micro + paid
    equity = sum(q * prices[security] * CENT for security, q in quantities.items())
    nav = close_cash + total_money(unsettled) + total_money(rights) + equity
    movement = sum(q * (prices[security] - marks[security]) * CENT for security, q in stock.items())
    need(nav == prior_nav + movement + earned - fees_micro, "account/nav_micro",
         "Баланс счета не совпал с переоценкой, начислениями и комиссией")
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
        "released_micro": released, "fees_micro": fees_micro,
        "failed_exits": sorted(key for key, order in orders.items() if order["required_exit"] and key in quantities),
        "decomposition": {
            "previous_nav_micro": prior_nav, "price_move_micro": movement,
            "earned_micro": earned, "paid_micro": paid,
            "cash_open_micro": open_cash, "dividends_available_at_open_micro": posted_before,
            "buy_with_fee_micro": buy_micro, "sale_to_settlement_micro": sale_micro,
        },
    }


def process(request, work=None):
    try:
        request = obj(request, "request")
        need(request.get("op") == "day", "op", "Ожидается day")
        need(request.get("synthetic") is True, "synthetic", "Дневной счет разрешен только на искусственном входе")
        return advance(request)
    except Blocked as error:
        return {"status": error.status, "issues": [{"key": error.key, "reason": error.reason}]}
