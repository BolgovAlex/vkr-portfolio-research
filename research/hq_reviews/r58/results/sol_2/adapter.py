from copy import deepcopy
from datetime import date as calendar_date


MODELS = ("H", "B", "M")
PASSES = ("nominal", "zero")
START = "2019-12-31"
CENT = 10_000
FEE_BP = 3


class Blocked(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(reason)
        self.status = status
        self.issue = {"key": key, "reason": reason}


def need(condition, key, reason, status="STOP"):
    if not condition:
        raise Blocked(status, key, reason)


def obj(value, key):
    need(isinstance(value, dict), key, "Ожидается объект JSON")
    return value


def sequence(value, key):
    need(isinstance(value, list), key, "Ожидается список JSON")
    return value


def integer(value, key, low=None):
    need(type(value) is int and (low is None or value >= low), key, "Недопустимое целое значение")
    return value


def identifier(value, key):
    need(isinstance(value, str) and bool(value.strip()), key, "Пустой или нестроковый ключ")
    return value


def day(value, key):
    try:
        valid = isinstance(value, str) and calendar_date.fromisoformat(value).isoformat() == value
    except ValueError:
        valid = False
    need(valid, key, "Ожидается дата YYYY-MM-DD")
    return value


def calendar_days(days):
    days = [day(d, "days") for d in sequence(days, "days")]
    need(days and days == sorted(set(days)), "days", "Календарь пуст, не упорядочен или содержит дубли")
    # Таблица сессий R25 начинается после готовой начальной оценки
    return [START, *days] if days[0] == "2020-01-02" else days


def rows_by_security(rows, prefix):
    result = {}
    for raw in sequence(rows, prefix):
        row = obj(raw, prefix)
        security = identifier(row["security_id"], prefix)
        need(security not in result, f"{prefix}/{security}", "Повтор строки выпуска")
        result[security] = row
    return result


def money_rows(rows, prefix, date_field, origin_latest, sessions):
    result = {}
    for raw in sequence(rows, prefix):
        row = obj(raw, prefix)
        security = identifier(row["security_id"], prefix)
        origin = day(row["origin"], prefix)
        key = security, origin
        issue_key = f"{prefix}/{security}/{origin}"
        need(key not in result, issue_key, "Повтор денежной записи")
        need(origin <= origin_latest, issue_key, "Дата возникновения позже закрытия")
        value = row[date_field]
        if date_field == "planned":
            need(day(value, issue_key) >= origin, issue_key, "Срок раньше начисления")
        elif value is not None:
            need(day(value, issue_key) > origin, issue_key, "Освобождение не позже продажи")
            need(value > sessions[-1] or value in sessions, issue_key, "Освобождение вне торговой сессии")
        result[key] = {"security_id": security, "origin": origin, date_field: value,
                       "amount_micro": integer(row["amount_micro"], issue_key, 0)}
    return result


def total_money(rows):
    return sum(row["amount_micro"] for row in rows.values())


def unpack_account(account, model, sessions):
    account = obj(account, "account")
    need(model in MODELS and account["model"] == model, "account.model", "Несовпадение книги")
    when = day(account["date"], "account.date")
    need(when in sessions, "account.date", "Нет предыдущего закрытия в календаре", "UNKNOWN")
    cash = integer(account["cash_micro"], "account.cash_micro", 0)
    stock = obj(account["stock"], "account.stock")
    marks = obj(account["marks_cents"], "account.marks_cents")
    need(stock.keys() == marks.keys(), "account.marks_cents", "Ключи позиций и отметок различаются")
    equity = 0
    for security, qty in stock.items():
        key = f"account.stock/{identifier(security, 'account.stock')}"
        equity += integer(qty, key, 1) * integer(marks[security], f"account.marks_cents/{security}", 1) * CENT
    pending = money_rows(account["unsettled"], "account.unsettled", "release", when, sessions)
    rights = money_rows(account["rights"], "account.rights", "planned", when, sessions)
    for (security, origin), row in pending.items():
        need(row["release"] is None or row["release"] > when,
             f"account.unsettled/{security}/{origin}", "Выручка уже должна быть свободной на предыдущем закрытии")
    nav = integer(account["nav_micro"], "account.nav_micro", 0)
    need(nav == cash + total_money(pending) + total_money(rights) + equity,
         "account.nav_micro", "Входящий NAV не сходится по четырем компонентам")
    return when, cash, stock, marks, pending, rights, nav


def upstream_responses(request):
    answers = [obj(request[field], field) for field in ("market", "income")]
    diagnostics, blockers = [], []
    for field, response in zip(("market", "income"), answers, strict=True):
        status = response["status"]
        need(status in ("OK", "UNKNOWN", "STOP"), field, "Недопустимый статус входа")
        diagnostics.extend(sequence(response.get("diagnostics", []), f"{field}.diagnostics"))
        if status != "OK":
            issues = sequence(response["issues"], f"{field}.issues")
            need(issues, f"{field}.issues", "Отсутствует причина остановки")
            for raw in issues:
                issue = obj(raw, f"{field}.issues")
                identifier(issue["key"], f"{field}.issues.key")
                identifier(issue["reason"], f"{field}.issues.reason")
                blockers.append((status, issue))
    if blockers:
        result = {"status": "STOP" if any(status == "STOP" for status, _ in blockers) else "UNKNOWN",
                  "issues": [issue for _, issue in blockers]}
        if diagnostics:
            result["diagnostics"] = diagnostics
        return None, result
    return (answers, diagnostics), None


def check_orders(rows, held, signal, previous, cash):
    orders = rows_by_security(rows, "orders")
    need(not orders or signal == previous, "signal", "Подачи допустимы только после закрытия сигнала")
    reserve = 0
    for security, order in orders.items():
        key = f"orders/{security}"
        quantity = integer(order["held"], key, 0)
        change = integer(order["change"], key)
        quote = integer(order["limit_cents"], key, 1)
        required = order["required_exit"]
        need(quantity == held.get(security, 0) and change and quantity + change >= 0,
             key, "Подача противоречит входящей позиции")
        need(type(required) is bool and (not required or change == -quantity),
             key, "Обязательный выход должен покрывать всю входящую позицию")
        reserve += max(change, 0) * quote * (CENT + FEE_BP)
    need(reserve <= cash, "orders/reserve_micro", "Лимитный резерв покупок превышает кассу сигнала")
    return orders, reserve


def check_market(market, stock, orders, when, sessions):
    prices = obj(market["prices_cents"], "market.prices_cents")
    needed = stock.keys() | orders.keys()
    for security in sorted(needed):
        key = f"market.prices_cents/{security}"
        need(security in prices and prices[security] is not None, key, "Отсутствует требуемая цена", "UNKNOWN")
        integer(prices[security], key, 1)
    actual = rows_by_security(market["fills"], "market.fills")
    missing, extra = orders.keys() - actual.keys(), actual.keys() - orders.keys()
    if missing:
        raise Blocked("STOP", f"market.fills/{min(missing)}", "Заявка отсутствует в полном журнале исполнений и отказов")
    if extra:
        raise Blocked("STOP", f"market.fills/{min(extra)}", "Исполнение без исходной заявки")

    for security, fill in actual.items():
        key = f"market.fills/{security}"
        order = orders[security]
        change = integer(fill["change"], key)
        filled = integer(fill["filled"], key)
        price = integer(fill["price_cents"], key, 1)
        fee = integer(fill["fee_micro"], key, 0)
        need(change == order["change"] and fill["required_exit"] is order["required_exit"]
             and price == prices[security], key, "Несовпадение заявки, признака выхода или отметки")
        expected = change if (price - order["limit_cents"]) * change <= 0 else 0
        need(filled == expected and fee == FEE_BP * abs(filled) * price,
             key, "Исполнение, отказ или комиссия противоречат цене и лимиту")
        release = fill["release"]
        if filled < 0 and release is not None:
            need(day(release, key) > when, key, "Освобождение выручки не позже продажи")
            need(release > sessions[-1] or release in sessions, key, "Освобождение вне торговой сессии")
        else:
            need(release is None, key, "Дата выручки без продажи")
    return prices, actual


def check_income(income, old, stock, when, sessions):
    grants = money_rows(income["earned"], "income.earned", "planned", when, sessions)
    paid = money_rows(income["paid"], "income.paid", "planned", when, sessions)
    remaining = money_rows(income["rights"], "income.rights", "planned", when, sessions)
    for key, row in grants.items():
        security, origin = key
        need(origin == when and key not in old and (stock.get(security, 0) > 0 or row["amount_micro"] == 0),
             f"income.earned/{security}/{origin}", "Начисление повторено, датировано вне сессии или без позиции")
    open_before_payment = old | grants
    for (security, origin), row in paid.items():
        need(open_before_payment.get((security, origin)) == row,
             f"income.paid/{security}/{origin}", "Платеж без неизмененного открытого права или повторный платеж")
    due = {key for key, row in open_before_payment.items() if row["planned"] <= when}
    if paid.keys() != due:
        security, origin = min(paid.keys() ^ due)
        raise Blocked("STOP", f"income.paid/{security}/{origin}", "Поток выплат расходится с PLAN_CLOSE")
    need(remaining == {key: row for key, row in open_before_payment.items() if key not in paid},
         "income.rights", "Итоговый реестр не равен входящим правам плюс начисления минус выплаты")
    earned_micro, paid_micro = total_money(grants), total_money(paid)
    need(earned_micro == integer(income["earned_micro"], "income.earned_micro", 0)
         and paid_micro == integer(income["paid_micro"], "income.paid_micro", 0),
         "income", "Суммы потоков расходятся со строками")
    return remaining, earned_micro, paid_micro


def advance(request):
    model = identifier(request["model"], "model")
    when = day(request["date"], "date")
    signal = day(request["signal"], "signal")
    sessions = calendar_days(request["days"])
    previous, cash, stock, marks, pending, old, previous_nav = unpack_account(request["account"], model, sessions)
    need(when in sessions and signal in sessions, "days", "Отсутствует дата сессии или сигнала", "UNKNOWN")
    need(sessions.index(when) == sessions.index(previous) + 1 and signal <= previous,
         "date", "Требуется ровно следующая сессия после своего закрытия")

    source, failure = upstream_responses(request)
    if failure:
        return failure
    (market, income), diagnostics = source
    orders, reserve = check_orders(request["orders"], stock, signal, previous, cash)
    prices, fills = check_market(market, stock, orders, when, sessions)
    rights, earned_micro, paid_micro = check_income(income, old, stock, when, sessions)

    open_cash = cash
    unsettled = {}
    for key, item in pending.items():
        if item["release"] == when:
            open_cash += item["amount_micro"]
        else:
            unsettled[key] = item

    quantities = dict(stock)
    buy_micro = cost_micro = turnover_micro = 0
    for security, fill in fills.items():
        q, price, fee = fill["filled"], fill["price_cents"], fill["fee_micro"]
        nominal = abs(q) * price * CENT
        balance = quantities.get(security, 0) + q
        if balance:
            quantities[security] = balance
        else:
            quantities.pop(security, None)
        if q > 0:
            buy_micro += nominal + fee
        elif q < 0:
            unsettled[security, when] = {"security_id": security, "origin": when, "release": fill["release"],
                                         "amount_micro": nominal - fee}
        cost_micro += fee
        turnover_micro += nominal
    need(buy_micro <= reserve and buy_micro <= open_cash, "fills/cash", "Покупки превысили резерв или свободные деньги")
    for (security, origin), item in sorted(unsettled.items()):
        if item["release"] is None:
            diagnostics.append({"key": f"unsettled/{security}/{origin}",
                                "reason": "Дата освобождения UNKNOWN, сумма учтена к расчету"})

    close_cash = open_cash - buy_micro + paid_micro
    market_values = {security: q * prices[security] * CENT for security, q in quantities.items()}
    equity = sum(market_values.values())
    nav = close_cash + total_money(unsettled) + total_money(rights) + equity
    price_micro = sum(q * (prices[security] - marks[security]) * CENT for security, q in stock.items())
    need(nav == previous_nav + price_micro + earned_micro - cost_micro,
         "nav_micro", "Баланс счета не совпал с переоценкой, начислениями и комиссией")
    unfilled_exits = sorted(security for security, order in orders.items()
                            if order["required_exit"] and quantities.get(security, 0))
    result = {
        "status": "OK",
        "account": {
            "model": model, "date": when, "cash_micro": close_cash,
            "unsettled": [unsettled[key] for key in sorted(unsettled)],
            "rights": [rights[key] for key in sorted(rights)],
            "stock": {k: quantities[k] for k in sorted(quantities)},
            "marks_cents": {k: prices[k] for k in sorted(quantities)}, "nav_micro": nav,
        },
        "price_micro": price_micro, "earned_micro": earned_micro, "paid_micro": paid_micro,
        "cost_micro": cost_micro, "turnover_micro": turnover_micro,
        "stock_over_80": 5 * equity > 4 * nav,
        "issues_over_10": sorted(k for k, value in market_values.items() if 10 * value > nav),
        "unfilled_exits": unfilled_exits,
        "continuation": {
            "status": "STOP" if unfilled_exits else "OK",
            "issues": [{"key": f"{when}/{key}", "reason": "Не состоялся обязательный выход"}
                       for key in unfilled_exits],
        },
    }
    if diagnostics:
        result["diagnostics"] = diagnostics
    return result


def process(request):
    try:
        request = obj(request, "request")
        need(request.get("op") == "advance", "op", "Поддерживается операция advance")
        return advance(request)
    except Blocked as error:
        return {"status": error.status, "issues": [error.issue]}
    except KeyError as error:
        return {"status": "STOP", "issues": [{"key": str(error.args[0]), "reason": "Отсутствует поле контракта"}]}


def join_states(days, left, right):
    """Соединяет две части своей линии по общему закрытому счету"""
    sessions = calendar_days(days)
    left, right = obj(left, "left"), obj(right, "right")
    mode, model = left["pass"], left["model"]
    need(mode in PASSES and mode == right["pass"], "pass", "Обе части должны относиться к одному проходу")
    need(model in MODELS and model == right["model"], "model", "Обе части должны относиться к одной книге")
    parts = []
    for envelope in (left, right):
        accounts = sequence(envelope["accounts"], "accounts")
        need(accounts, "accounts", "Пустая часть последовательности")
        indices = [sessions.index(unpack_account(state, model, sessions)[0]) for state in accounts]
        need(indices == list(range(indices[0], indices[0] + len(indices))),
             "accounts", "Порядок нарушен или между состояниями есть пропуск")
        parts.append(accounts)
    head, tail = parts
    need(head[-1] == tail[0], "accounts/boundary", "Нет одного и того же закрытого счета на стыке")
    return {"pass": mode, "model": model, "accounts": deepcopy(head + tail[1:])}
