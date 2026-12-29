"""Дневной цикл R92 и независимая сверка переоценки на общей границе"""

from collections import defaultdict
from copy import deepcopy
from decimal import Decimal
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parents[2]


def _load(name, path, expected):
    if sha256(path.read_bytes()).hexdigest() != expected:
        raise ImportError(f"Контроль кода не пройден для {path.name}")
    spec = spec_from_file_location(name, path)
    module = module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


kit = _load("_r92_sol2_kit", HERE / "kit.py",
            "5b396533be601496a423868be7f1dcc958c6554e25ac774a0b52bcdc2c2e9010")
# Общий календарь, прежний формат и показатели R84 используются без его вызова решения
_legacy = _load("_r92_sol2_r84_driver", HERE.parent / "r84" / "results/sol_2/driver.py",
                "8a92a056ba942f54effb3bf06c18d748521a3cde962ae6f0e7489ba3bbe49a79")
from _r92_sol2_r84_driver import (  # noqa: E402
    BP, CENT_MICRO, MODELS, START_NAV, Rejected, available_through, balance, calendar_grid,
    check_account_identity, coverage_for, field, integer, money_sum, reply, require,
)


def price_at(prices, code, key):
    value = field(prices, code, key)
    require(value not in (None, "", "UNKNOWN"), f"{key}/{code}", "Нет необходимой отметки", "UNKNOWN")
    return integer(value, f"{key}/{code}", 1)


def check_signal_marks(month, previous, signal):
    if previous is None:
        return
    key = f"signals/{signal}/marks_cents"
    current = field(month, "marks_cents", f"signals/{signal}")
    observed = field(previous["observation"], "prices_cents", f"sessions/{signal}")
    require(isinstance(current, dict) and isinstance(observed, dict), key, "Ожидается словарь отметок")
    for code in sorted(current.keys() & observed.keys()):
        require(price_at(current, code, key) == price_at(observed, code, f"sessions/{signal}/prices_cents"),
                f"{key}/{code}", "Цена сигнала расходится с закрытием той же даты")


def indexed(rows, key):
    require(isinstance(rows, list), key, "Ожидается список")
    result = {}
    for row in rows:
        code = field(row, "security_id", key)
        require(isinstance(code, str) and code and code not in result, key, "Повтор или неверный код")
        result[code] = row
    return result


def revalue(previous, step):
    """Сверить проводку из сохраненных строк и цен, в микро-USD по коду и счету"""
    model = field(previous, "model", "previous")
    when = field(step, "date", model)
    key = f"{model}/{when}"
    day = field(step, "day", key)
    current = check_account_identity(field(day, "account", key), model, when, key)
    closing = field(step, "close", key)
    observation = field(step, "observation", key)
    awards = field(step, "actions", key)
    before, after = balance(previous, f"{key}/previous"), balance(current, f"{key}/account")
    open_stock, closed_stock = previous["stock"], current["stock"]
    orders = indexed(field(step, "orders", key), f"{key}/orders")
    fills = indexed(field(closing, "fills", f"{key}/close"), f"{key}/fills")
    require(orders.keys() == fills.keys(), f"{key}/fills", "Подачи и строки исполнения расходятся")
    observed = field(observation, "prices_cents", f"{key}/observation")
    prices = field(closing, "prices_cents", f"{key}/close")
    require(isinstance(prices, dict) and isinstance(observed, dict), f"{key}/prices_cents",
            "Ожидается словарь цен")
    necessary = open_stock.keys() | orders.keys()
    require(not (prices.keys() - necessary or closed_stock.keys() - necessary),
            f"{key}/stock", "Цена или остаток вне входящих акций и подач")

    rows, fees = [], 0
    failed = []
    for code in sorted(necessary):
        subkey = f"{key}/{code}"
        price = price_at(prices, code, f"{key}/close/prices_cents")
        require(price == price_at(observed, code, f"{key}/observation/prices_cents"),
                subkey, "Цена ответа не совпадает с исходным Close")
        q0, q1 = open_stock.get(code, 0), closed_stock.get(code, 0)
        order, fill = orders.get(code), fills.get(code)
        qty, fee = 0, 0
        if fill is not None:
            qty = integer(field(fill, "filled", subkey), f"{subkey}/filled")
            fee = integer(field(fill, "fee_micro", subkey), f"{subkey}/fee_micro", 0)
            change = integer(field(order, "change", subkey), f"{subkey}/change")
            limit = integer(field(order, "limit_cents", subkey), f"{subkey}/limit_cents", 1)
            mandatory = field(order, "required_exit", subkey)
            require(type(mandatory) is bool and field(fill, "required_exit", subkey) is mandatory
                    and integer(field(order, "held", subkey), f"{subkey}/held", 0) == q0
                    and change != 0 and q0 + change >= 0 and (not mandatory or change == -q0),
                    subkey, "Подача противоречит входящему остатку")
            require(integer(field(fill, "change", subkey), f"{subkey}/fill/change") == change
                    and price_at(fill, "price_cents", subkey) == price
                    and qty == (change if (price - limit) * change <= 0 else 0)
                    and fee == 3 * abs(qty) * price, subkey, "Исполнение, лимит или комиссия расходятся с подачей")
            if mandatory and q1:
                failed.append(code)
        require(q1 == q0 + qty, subkey, "Остаток выпуска расходится с исполнением")
        mark = previous["marks_cents"][code] if q0 else None
        new_mark = current["marks_cents"][code] if q1 else None
        require(not q1 or new_mark == price, f"{subkey}/marks_cents", "Новая отметка не равна Close")
        move = q0 * (price - mark) * CENT_MICRO if q0 else 0
        trade = qty * price * CENT_MICRO
        equity_change = (q1 * (new_mark or 0) - q0 * (mark or 0)) * CENT_MICRO
        require(equity_change == move + trade, subkey, "Изменение оценки выпуска расходится")
        rows.append(dict(security_id=code, opening_qty=q0, closing_qty=q1, filled_qty=qty,
                         previous_mark_cents=mark, close_cents=price, account_mark_cents=new_mark,
                         price_move_micro=move, trade_at_close_micro=trade,
                         equity_change_micro=equity_change, fee_micro=fee))
        fees += fee

    require(field(day, "failed_exits", key) == failed, f"{key}/failed_exits",
            "Список обязательных выходов расходится с остатками")
    earned = money_sum(field(awards, "earned", key), f"{key}/earned")
    require(earned == integer(field(awards, "earned_micro", key), f"{key}/earned_micro", 0),
            f"{key}/earned_micro", "Начисления расходятся со строками")
    require(fees == integer(field(day, "fees_micro", key), f"{key}/fees_micro", 0),
            f"{key}/fees_micro", "Комиссия расходится с исполнениями")
    move = sum(row["price_move_micro"] for row in rows)
    require(sum(row["equity_change_micro"] for row in rows) == after["securities_micro"] - before["securities_micro"],
            f"{key}/equity", "Итог движения стоимости акций не сходится")
    actual = after["nav_micro"] - before["nav_micro"]
    expected = move + earned - fees
    require(actual == expected, f"{key}/nav_micro", "Изменение NAV не сходится до микро-USD")
    if "decomposition" in day:
        report = day["decomposition"]
        for name, value in (("previous_nav_micro", before["nav_micro"]), ("price_move_micro", move),
                            ("earned_micro", earned)):
            require(integer(field(report, name, key), f"{key}/decomposition/{name}") == value,
                    f"{key}/decomposition/{name}", "Разложение дневного адаптера расходится со строками")
    return dict(by_security=rows, price_move_micro=move, new_rights_micro=earned, commission_micro=fees,
                nav_change_micro=actual, expected_change_micro=expected, residual_micro=actual - expected,
                without_revaluation_error_micro=actual - (earned - fees),
                cancellation_micro=sum(abs(row["price_move_micro"]) for row in rows) - abs(move))


def drive(case, calendar, model, call):
    """Вызвать переданные операции и вернуть только подтвержденные закрытия"""
    year = case.get("year") if isinstance(case, dict) else None
    start = f"{int(year) - 1}-12-31" if year in ("2019", "2021") else None
    initial = {
        "model": model, "date": start, "nav_micro": START_NAV, "cash_micro": START_NAV,
        "stock": {}, "marks_cents": {}, "rights": [], "unsettled": [],
    }
    path = {"year": year, "model": model, "calendar": deepcopy(calendar),
            "status": "OK", "initial": initial, "days": [], "issues": []}
    account = initial
    failed_exits = set()
    stop_date, stop_op = start, "calendar"
    try:
        require(model in MODELS, "model", "Книга вне R92")
        require(field(case, "label", "case") == "SYNTHETIC", "case/label",
                "Допустим только вымышленный вход R92")
        trading, windows = calendar_grid(calendar, year)
        sessions = field(case, "sessions", "case")
        signals = field(case, "signals", "case")
        require(isinstance(sessions, dict) and isinstance(signals, dict),
                "case", "Срезы и сигналы должны быть отображениями по дате")
        limit = available_through(case, trading)
        if "through" in case:
            path.update(prefix=True, available_through=limit)
        else:
            require(set(sessions) <= set(trading[1:]), "sessions", "Дата сессии вне сетки")
            require(set(signals) <= windows.keys(), "signals", "Сигнал вне сетки")

        by_open = {first: signal for signal, (first, _) in windows.items()}
        signal = start
        for when in trading[1:]:
            if when > limit:
                break
            opening_signal = by_open.get(when)
            if opening_signal is not None and failed_exits:
                stop_date, stop_op = opening_signal, "decide"
                require(False, "failed_exits", "Не исполнен обязательный выход: "
                        + ", ".join(sorted(failed_exits)))
            stop_date, stop_op = when, "observation"
            require(when in sessions, f"sessions/{when}", "Нет сессии в ожидаемом окне", "UNKNOWN")
            decision, orders, reserve = None, [], 0
            if opening_signal is not None:
                signal = opening_signal
                stop_date, stop_op = signal, "decide"
                signal_account = account
                if path["days"]:
                    signal_account = field(path["days"][-1]["day"], "decision_account", "day")
                    require(signal_account is not None, "day/decision_account",
                            "Нет счета для решения", "UNKNOWN")
                check_account_identity(signal_account, model, signal, "decide/account")
                month = field(signals, signal, "signals")
                require((field(month, "next_session", f"signals/{signal}"),
                         field(month, "end", f"signals/{signal}")) == windows[signal],
                        f"signals/{signal}", "Сигнал не совпал с календарем")
                check_signal_marks(month, path["days"][-1] if path["days"] else None, signal)
                try:
                    request = kit.decision(year, model, signal, month,
                                           field(case, "template", "case"), signal_account)
                    digest = kit.digest(request)
                except (KeyError, FileNotFoundError) as error:
                    require(False, f"signals/{signal}", f"Срез или привязка неполны: {error}", "UNKNOWN")
                except (TypeError, ValueError) as error:
                    require(False, f"signals/{signal}", f"Неверная привязка решения: {error}")
                decision = reply(call, request)
                require(field(decision, "request_sha256", "decide") == digest, "decide/request_sha256",
                        "Ответ относится к другому запросу")
                targets = field(decision, "targets", "decide")
                require(isinstance(targets, dict) and isinstance(field(decision, "proof", "decide"), dict),
                        "decide", "Неверная форма целей или свидетельства")
                stop_op = "packet"
                packet = {key: request[key] for key in ("synthetic", "year", "model", "signal", "date",
                                                        "account", "active", "marks_cents", "next_session")}
                packet = reply(call, dict(packet, op="packet", targets=targets))
                orders = field(packet, "orders", "packet")
                require(isinstance(orders, list), "packet/orders", "Ожидается список подач")
                reserve = integer(field(packet, "reserve_micro", "packet"), "packet/reserve_micro", 0)

            stop_date, stop_op = when, "observation"
            observation = field(sessions, when, "sessions")
            key = f"sessions/{when}"
            require(field(observation, "signal", key) == signal, f"{key}/signal",
                    "Срез относится к другому окну")
            ids = field(observation, "ids", key)
            events = field(observation, "events", key)
            coverage = coverage_for(ids, events, key)
            day_request = dict(synthetic=True, year=year, model=model, signal=signal,
                               date=when, calendar=calendar, account=account)
            stop_op = "rights"
            actions = reply(call, dict(day_request, op="rights", ids=ids, events=events, coverage=coverage))
            stop_op = "close"
            necessary = set(field(account, "stock", "account"))
            for order in orders:
                code = field(order, "security_id", "order")
                require(isinstance(code, str) and code, "order/security_id", "Неверный код подачи")
                necessary.add(code)
            quotes = field(observation, "prices_cents", key)
            require(isinstance(quotes, dict), f"{key}/prices_cents", "Ожидается словарь цен")
            prices = {code: quotes[code] for code in sorted(necessary)
                      if quotes.get(code) not in (None, "", "UNKNOWN")}
            close = reply(call, dict(day_request, op="close", orders=orders, prices_cents=prices))

            stop_op = "day"
            day = reply(call, dict(day_request, op="day", orders=orders, reserve_micro=reserve,
                                   actions=actions, close=close))
            next_account = check_account_identity(field(day, "account", "day"), model, when, "day/account")
            exits = field(day, "failed_exits", "day")
            require(isinstance(exits, list) and all(isinstance(code, str) and code for code in exits),
                    "day/failed_exits", "Неверный список обязательных выходов")
            failed_exits.update(exits)
            step = dict(signal=signal, date=when, observation=observation, decision=decision,
                        orders=orders, reserve_micro=reserve, actions=actions, close=close, day=day)
            revalue(account, step)
            path["days"].append(deepcopy(step))
            account = next_account
    except Rejected as error:
        path.update(status=error.status, issues=error.issues, stop_date=stop_date, stop_op=stop_op)
    return path



def compare(paths):
    """Сохранить формат R84 и добавить проверенные движения по выпускам"""
    result = _legacy.compare(paths)
    if result["status"] != "OK":
        return result
    try:
        count = result["transitions"]
        for model in MODELS:
            path, book = paths[model], result["books"][model]
            previous = path["initial"]
            by_security = defaultdict(int)
            cancellation = total = 0
            for daily, step in zip(book["daily"], path["days"][:count], strict=True):
                audit = revalue(previous, step)
                require(audit["price_move_micro"] == daily["price_move_micro"], f"{model}/{step['date']}",
                        "Сверка выпуска не согласуется со сравнением R84")
                daily["revaluation"] = audit
                for item in audit["by_security"]:
                    by_security[item["security_id"]] += item["price_move_micro"]
                total += audit["price_move_micro"]
                cancellation += audit["cancellation_micro"]
                previous = step["day"]["account"]
            require(total == book["accounting_micro"]["price_move"] == sum(by_security.values()),
                    model, "Итог переоценки по выпускам не сходится")
            book["growth_micro"] = book["nav_micro"] - book["initial_nav_micro"]
            book["linear_growth_bp"] = float(Decimal(book["growth_micro"]) * BP / book["initial_nav_micro"])
            book["price_audit"] = dict(price_move_micro=total, daily_cancellation_sum_micro=cancellation,
                                       by_security_micro=dict(sorted(by_security.items())), residual_micro=0)
        for pair, row in result["pairs"].items():
            left, right = pair.split("-")
            row["price_move_diff_micro"] = (result["books"][left]["price_audit"]["price_move_micro"]
                                            - result["books"][right]["price_audit"]["price_move_micro"])
        return result
    except Rejected as error:
        return {"year": result["year"], "status": error.status, "limits": result["limits"], "issues": error.issues}
