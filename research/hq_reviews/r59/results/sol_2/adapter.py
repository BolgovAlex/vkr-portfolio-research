from copy import deepcopy
from datetime import date
from hashlib import sha256
import json


MODELS = ("H", "B", "M")
PATHS = ("nominal", "zero")
CENT = 10_000
FEE_BP = 3
START_CASH = 100_000_000_000
FAILURES = ("STOP", "UNKNOWN")


class Failure(ValueError):
    def __init__(self, key, reason, status="STOP", *, issues=None):
        super().__init__(reason)
        self.issues = issues if issues is not None else [{"key": key, "reason": reason}]
        self.status = status


def require(ok, key, reason, status="STOP"):
    if not ok:
        raise Failure(key, reason, status)


def day(value):
    try:
        return isinstance(value, str) and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def integer(value, key, minimum=None):
    require(type(value) is int and (minimum is None or value >= minimum), key, "Ожидается целое в допустимых границах")
    return value


def object_value(value, key):
    require(isinstance(value, dict), key, "Ожидается объект JSON")
    return value


def indexed(rows, key, fields):
    require(isinstance(rows, list), key, "Ожидается список строк")
    result = {}
    for row in rows:
        object_value(row, key)
        values = tuple(row[field] for field in fields)
        require(all(isinstance(value, str) and value for value in values), key, "Неверный ключ строки")
        require(values not in result, key + "/" + "/".join(values), "Повтор строки")
        result[values] = row
    return result


def empty_account(model, signal):
    return {"model": model, "date": signal, "cash_micro": START_CASH, "unsettled": [],
            "rights": [], "stock": {}, "marks_cents": {}, "nav_micro": START_CASH}


def outcome(answer, key):
    object_value(answer, key)
    if answer.get("status") == "OK":
        return
    status, issues = answer.get("status"), answer.get("issues")
    require(status in FAILURES and isinstance(issues, list) and issues, key, "Неверный статус или пустая причина")
    for issue in issues:
        require(isinstance(issue, dict)
                and all(isinstance(issue.get(f), str) and issue[f] for f in ("key", "reason")),
                key, "Неверная запись причины")
    raise Failure(key, "Зависимый расчет остановлен", status, issues=issues)


def checked_packet(result, account, key):
    targets = object_value(result["targets"], key + "/targets")
    object_value(result["evidence"], key + "/evidence")
    marks = object_value(result.get("marks_cents", {}), key + "/marks_cents")
    require(set(marks) <= set(targets), key + "/marks_cents", "Отметка вне состава решения")
    orders = indexed(result["orders"], key + "/orders", ("security_id",))
    require(all(i in targets for (i,) in orders), key + "/orders", "Заявка без цели")
    reserve = 0
    for security, value in targets.items():
        target_key = key + "/" + security
        object_value(value, target_key)
        shares = integer(value["shares"], target_key, 0)
        require(isinstance(value["rule"], str) and value["rule"], target_key, "Не указано правило цели")
        held = account["stock"].get(security, 0)
        raw = shares - held
        mark = marks.get(security, account["marks_cents"].get(security))
        if security in marks:
            integer(mark, target_key + "/mark", 1)
            require(mark == account["marks_cents"].get(security, mark), target_key + "/mark",
                    "Отметка сигнала расходится со своим счетом")
        order = orders.get((security,))
        if order is None:
            require(raw >= 0, target_key, "Продажа отсутствует в пакете")
            continue
        change = integer(order["change"], target_key)
        limit = integer(order["limit_cents"], target_key, 1)
        require(integer(order["held"], target_key, 0) == held
                and (0 < change <= raw or change < 0 and change == raw),
                target_key, "Подача противоречит цели или входящей позиции")
        required = order["required_exit"]
        require(type(required) is bool and (not required or change == -held),
                target_key, "Обязательный выход требует продажи всего остатка")
        if mark is not None:
            expected = mark * 105 // 100 if change > 0 else (mark * 95 + 99) // 100
            require(limit == expected, target_key + "/limit", "Лимит расходится с отметкой сигнала")
        reserve += max(change, 0) * limit * (CENT + FEE_BP)
    require(integer(result["reserve_micro"], key + "/reserve_micro", 0) == reserve,
            key + "/reserve_micro", "Объявленный резерв расходится с заявками")
    require(reserve <= account["cash_micro"], key + "/reserve_micro", "Резерв превышает свободные деньги на сигнале")
    return {"targets": targets, "orders": [orders[k] for k in sorted(orders)], "reserve_micro": reserve}


def amount_total(rows):
    return sum(row["amount_micro"] for row in rows)


def check_rights(start, income, end, when, key):
    fields = ("security_id", "origin")
    old = indexed(start["rights"], key + "/prior_rights", fields)
    earned = indexed(income["earned"], key + "/earned", fields)
    paid = indexed(income["paid"], key + "/paid", fields)
    remaining = indexed(end["rights"], key + "/rights", fields)
    require(not old.keys() & earned.keys(), key + "/earned", "Право уже было начислено")
    for (security, origin), row in earned.items():
        amount = integer(row["amount_micro"], key + "/earned/" + security, 0)
        planned = row["planned"]
        require(origin == when and day(planned) and planned >= origin
                and (start["stock"].get(security, 0) > 0 or amount == 0),
                key + "/earned/" + security, "Начисление расходится с датой или входящей позицией")
    before_pay = old | earned
    expected_paid = {k: row for k, row in before_pay.items() if row["planned"] <= when}
    require(paid == expected_paid, key + "/paid", "Выплаты расходятся с действующими правами и сроками")
    require(remaining == {k: row for k, row in before_pay.items() if k not in paid}
            and end["rights"] == income["rights"], key + "/rights", "Остаток прав расходится с начислениями и выплатами")
    amounts = amount_total(earned.values()), amount_total(paid.values())
    require(amounts == (integer(income["earned_micro"], key + "/earned_micro", 0),
                        integer(income["paid_micro"], key + "/paid_micro", 0)),
            key + "/income", "Суммы прав расходятся со строками")
    return amounts


def checked_session(request, answer, shared_prices, session_days, horizon, key):
    market, income, advance = (answer[name] for name in ("market", "income", "advance"))
    for name in ("market", "income", "advance"):
        outcome(answer[name], key + "/" + name)

    start = request["account"]
    when = request["date"]
    end = object_value(advance["account"], key + "/account")
    require(end["model"] == request["model"] and end["date"] == when,
            key + "/account", "Закрытие принадлежит другой книге или сессии")
    prices = object_value(market["prices_cents"], key + "/prices_cents")
    for security, price in prices.items():
        field = key + "/prices_cents/" + security
        integer(price, field, 1)
        require(price == shared_prices.get(security, price), field, "Цена расходится между книгами на общей сессии")

    orders = indexed(request["orders"], key + "/orders", ("security_id",))
    fills = indexed(market["fills"], key + "/fills", ("security_id",))
    require(fills.keys() == orders.keys(), key + "/fills", "Журнал должен содержать каждую заявку и отказ")
    needed = start["stock"].keys() | {i for (i,) in orders}
    for security in sorted(needed - prices.keys()):
        raise Failure(key + "/prices_cents/" + security, "Отсутствует необходимая цена", "UNKNOWN")
    pending = {}
    cash = start["cash_micro"]
    for row in start["unsettled"]:
        if row["release"] == when:
            cash += row["amount_micro"]
        else:
            pending[row["security_id"], row["origin"]] = row

    holdings = dict(start["stock"])
    cost = turnover = 0
    unfilled_exits = []
    for (security,), order in orders.items():
        fill = fills[(security,)]
        field = key + "/fills/" + security
        price = integer(fill["price_cents"], field, 1)
        require(prices.get(security) == price and fill["change"] == order["change"]
                and fill["required_exit"] is order["required_exit"], field, "Исполнение расходится с заявкой или ценой")
        change = order["change"]
        filled = change if (price - order["limit_cents"]) * change <= 0 else 0
        fee = abs(filled) * price * FEE_BP
        require(integer(fill["filled"], field) == filled and integer(fill["fee_micro"], field, 0) == fee,
                field, "Исполнение, отказ или комиссия расходятся с лимитом")
        release = fill["release"]
        require(release is None or filled < 0 and day(release) and release > when,
                field + "/release", "Освобождение возможно только после продажи")
        require(release is None or release > horizon or release in session_days,
                field + "/release", "Освобождение внутри горизонта должно приходиться на сессию")
        nominal = abs(filled) * price * CENT
        if filled > 0:
            cash -= nominal + fee
        elif filled < 0:
            pending[security, when] = {"security_id": security, "origin": when, "release": release,
                                       "amount_micro": nominal - fee}
        held = holdings.get(security, 0) + filled
        if held:
            holdings[security] = held
        else:
            holdings.pop(security, None)
        if order["required_exit"] and not filled:
            unfilled_exits.append(security)
        cost += fee
        turnover += nominal
    require(cash >= 0, key + "/cash_micro", "Покупки требуют денег до фактической выплаты")

    earned, paid = check_rights(start, income, end, when, key)
    cash += paid
    require(integer(end["cash_micro"], key + "/cash_micro", 0) == cash,
            key + "/cash_micro", "Касса не сходится с доступной выручкой, покупками и выплатами")
    observed_pending = indexed(end["unsettled"], key + "/unsettled", ("security_id", "origin"))
    require(observed_pending == pending, key + "/unsettled", "Очередь расходится со сроками освобождения и продажами")
    require(end["stock"] == holdings, key + "/stock", "Закрытые позиции расходятся с исполнениями")

    require(end["marks_cents"] == {i: prices[i] for i in holdings}, key + "/marks_cents", "Отметки расходятся с ценами")
    movement = sum(q * (prices[i] - start["marks_cents"][i]) * CENT for i, q in start["stock"].items())
    equity = sum(q * prices[i] * CENT for i, q in holdings.items())
    nav = cash + amount_total(end["unsettled"]) + amount_total(end["rights"]) + equity
    require(nav == end["nav_micro"] == start["nav_micro"] + movement + earned - cost,
            key + "/nav_micro", "Две формулы NAV расходятся")
    expected = {"price_micro": movement, "earned_micro": earned, "paid_micro": paid, "cost_micro": cost,
                "turnover_micro": turnover, "stock_over_80": 5 * equity > 4 * nav,
                "issues_over_10": sorted(i for i, q in holdings.items() if q * prices[i] * CENT * 10 > nav),
                "unfilled_exits": sorted(unfilled_exits)}
    for field, value in expected.items():
        require(advance[field] == value, key + "/" + field, "Показатель закрытия расходится с движением счета")
    return end, prices


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def decision_windows(path, slots):
    require(path in PATHS, "path", "Неизвестный проход")
    require(isinstance(slots, list) and slots and len(slots) % len(MODELS) == 0,
            "slots", "Нужны полные тройки H, B, M")
    groups = []
    previous_day = None
    seen = set()
    modes = set()
    for head in range(0, len(slots), len(MODELS)):
        group = [object_value(row, "slots") for row in slots[head:head + len(MODELS)]]
        signal, days = group[0]["signal"], group[0]["days"]
        require(day(signal) and (previous_day is None or signal == previous_day),
                "slots/signal", "Сигнал должен совпадать с предыдущим закрытием")
        require(isinstance(days, list) and days and all(day(d) for d in days)
                and days == sorted(set(days)) and signal < days[0],
                signal + "/days", "Сессии окна должны идти по порядку после сигнала")
        for model, slot in zip(MODELS, group, strict=True):
            slot_id = integer(slot["slot"], signal + "/slot", 1)
            authorization = slot["authorization"]
            require(slot["model"] == model and slot["path"] == path and slot["signal"] == signal
                    and slot["days"] == days and slot_id not in seen,
                    signal + "/slots/" + model, "Слот расходится с датой, порядком или проходом")
            require(authorization in ("NOT_GRANTED", "GRANTED", "SYNTHETIC_ONLY"),
                    signal + "/slots/" + model, "Неизвестное состояние допуска")
            seen.add(slot_id)
            modes.add(authorization)
        previous_day = days[-1]
        groups.append((signal, days, group))
    require("SYNTHETIC_ONLY" not in modes or modes == {"SYNTHETIC_ONLY"},
            "slots/authorization", "Искусственные слоты требуют отдельного прохода")
    return groups


class Trace:
    def __init__(self, path, call, save):
        self.path = path
        self.call = call
        self.save = save
        self.scope = "R59_ACCOUNT"
        self.locate(None, None, None)

    def locate(self, slot, model, date):
        self.place = {"path": self.path, "slot": slot, "model": model, "date": date}
        self.key = f"{self.path}/{model}/{date}"
        self.request = None
        self.answer = None

    def invoke(self, op, account, **extras):
        self.request = {"op": op, **self.place, "account": deepcopy(account), **deepcopy(extras)}
        args = deepcopy(self.request)
        try:
            answer = self.call(args)
            self.answer = json.loads(canonical(answer))
        except Exception as error:
            raise Failure(self.key + "/" + op, f"{type(error).__name__}: {error}") from error
        require(args == self.request, self.key + "/" + op, "Обработчик изменил запрос")
        outcome(self.answer, self.key + "/" + op)
        return self.answer

    def record(self, kind, **extras):
        row = {"kind": kind, **self.place, "scope": self.scope,
               "request": self.request, "response": self.answer, **extras}
        try:
            self.save(deepcopy(row))
        except Exception as error:
            raise Failure(self.key + "/save", f"{type(error).__name__}: {error}") from error


def blocked_next(advance, key):
    continuation = advance.get("continuation")
    if continuation is not None:
        try:
            outcome(continuation, key + "/continuation")
        except Failure as error:
            return error
    exits = advance["unfilled_exits"]
    if exits:
        return Failure(key, "Остались обязательные выходы", issues=[
            {"key": key + "/unfilled_exits/" + security, "reason": "Не состоялся обязательный выход"}
            for security in exits
        ])
    return None


def walk(path, slots, call, save):
    """Принимает следующий день только после согласованного закрытия H, B и M"""
    trace = Trace(path, call, save)
    accounts, partial, unresolved = {}, {}, {}
    first_signal = last_common = None
    try:
        groups = decision_windows(path, deepcopy(slots))
        first_signal = last_common = groups[0][0]
        horizon = groups[-1][1][-1]
        session_days = {d for _, days, _ in groups for d in days}
        accounts = {m: empty_account(m, first_signal) for m in MODELS}
        if groups[0][2][0]["authorization"] == "SYNTHETIC_ONLY":
            trace.scope = "SYNTHETIC_ONLY"
        else:
            require(len(groups) == 12 and sum(len(days) for _, days, _ in groups) == 252
                    and first_signal == "2019-12-31" and horizon == "2020-12-30",
                    path + "/slots", "Для годового прохода нужны все 36 слотов и 252 сессии")
        for signal, days, group in groups:
            packages = {}
            for slot in group:
                if slot["model"] in unresolved:
                    trace.locate(slot["slot"], slot["model"], signal)
                    raise unresolved[slot["model"]]
            for slot in group:
                model = slot["model"]
                trace.locate(slot["slot"], model, signal)
                require(slot["authorization"] != "NOT_GRANTED", trace.key + "/decision",
                        "Годовой слот NOT_GRANTED")
                answer = trace.invoke("decision", accounts[model])
                package = checked_packet(answer, accounts[model], trace.key + "/decision")
                digest = sha256(canonical(package).encode("utf-8")).hexdigest()
                trace.record("decision", next_session=days[0], packet=package, packet_sha256=digest)
                packages[model] = package["orders"]

            for when in days:
                shared_prices = {}
                for slot in group:
                    model = slot["model"]
                    trace.locate(slot["slot"], model, when)
                    orders = packages[model] if when == days[0] else []
                    answer = trace.invoke("session", accounts[model], signal=signal, orders=orders)
                    end, prices = checked_session(trace.request, answer, shared_prices, session_days, horizon, trace.key)
                    trace.record("session")
                    partial[model] = deepcopy(end)
                    shared_prices.update(prices)
                    blocker = blocked_next(answer["advance"], trace.key)
                    if blocker is not None:
                        unresolved.setdefault(model, blocker)
                accounts, partial = partial, {}
                last_common = when
    except (Failure, KeyError, TypeError) as error:
        if not isinstance(error, Failure):
            error = Failure(trace.key, f"Неполная или неверная запись: {error}")
        details = {"status": error.status, "issues": error.issues, "last_common": last_common,
                   "partial_accounts": partial}
        try:
            trace.record("stop", **details)
        except Failure as write_error:
            details["issues"] = error.issues + write_error.issues
        return {**details, "accounts": accounts, "first_signal": first_signal, "scope": trace.scope}
    next_issues = [issue for error in unresolved.values() for issue in error.issues]
    return {"status": "OK", "first_signal": first_signal, "last_common": last_common, "accounts": accounts,
            "scope": trace.scope,
            "next_decision_issues": next_issues}
