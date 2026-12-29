"""Датированный цикл R93 с раздельными ценами исполнения и отметки в R97"""

from copy import deepcopy

from r97_sol_2_checks import SYNTHETIC_IDS, check_close, ledger, load_pinned, required_price


kit = load_pinned("_r97_sol_2_kit", "r93/kit.py",
                  "bf141d73464a3b416e556e23a1e6ec8184f9573c9f7a7abefc091ff023e04b68")
load_pinned("_r97_sol_2_r92", "r92/results/sol_2/driver.py",
            "cebf36ab9d73c00f13cbc05dfe668fd7e457f31aa5fbd134c1c86414e60ad33b")
from _r97_sol_2_r92 import (
    CENT_MICRO, MODELS, START_NAV, Rejected, available_through, balance, calendar_grid, check_account_identity,
    check_signal_marks, coverage_for, field, integer, money_sum, reply, require,
)


def check_codes(codes, key):
    require(all(isinstance(code, str) and code in SYNTHETIC_IDS for code in codes), key,
            "Код выпуска вне вымышленной сетки R93")


def check_decision_account(account, decision, at_signal, key):
    if not at_signal:
        require(decision is None, key, "Счет для решения вне даты сигнала")
        return
    require(decision is not None, key, "Нет счета для решения", "UNKNOWN")
    expected = account.copy()
    posted = expected.pop("paid_at_close", [])
    expected["cash_micro"] -= money_sum(posted, key)
    expected["rights"] = sorted(account["rights"] + posted, key=lambda row: (row["security_id"], row["origin"]))
    require(decision == expected, key, "Счет на сигнале расходится с закрытием и выплатами")


def verify_day(previous, step, calendar):
    """Сверить принятый день с исходной отметкой и денежным тождеством"""
    when, signal = step["date"], step["signal"]
    key = f"{previous['model']}/{when}"
    day, closing, actions = step["day"], step["close"], step["actions"]
    account = field(day, "account", key)
    before, after = balance(previous, f"{key}/previous"), balance(account, f"{key}/account")
    open_stock = previous["stock"]
    orders = ledger.check_orders(step["orders"], step["reserve_micro"], open_stock, signal,
                                 previous["date"], before["free_cash_micro"])
    prices, fills = check_close(closing, open_stock, orders, when, calendar)
    observed = field(step["observation"], "prices_cents", f"{key}/observation")
    require(all(price == required_price(observed, code, f"{key}/observation/prices_cents")
                for code, price in prices.items()), f"{key}/close/prices_cents",
            "Отметка C расходится с наблюдением")

    quant = {code: open_stock.get(code, 0) + fills.get(code, {}).get("filled", 0) for code in prices}
    quant = {code: qty for code, qty in quant.items() if qty}
    require(account["stock"] == quant and account["marks_cents"] == {code: prices[code] for code in quant},
            f"{key}/account/stock", "Закрытие расходится с исполнениями или отметками C")
    failed = sorted(code for code, order in orders.items() if order["required_exit"] and code in quant)
    require(day["failed_exits"] == failed, f"{key}/failed_exits", "Не совпали обязательные выходы")

    movement = sum(qty * (prices[code] - previous["marks_cents"][code]) * CENT_MICRO
                   for code, qty in open_stock.items())
    slip = sum(fill["filled"] * (fill["price_cents"] - prices[code]) * CENT_MICRO
               for code, fill in fills.items())
    fees = sum(fill["fee_micro"] for fill in fills.values())
    earned = money_sum(field(actions, "earned", key), f"{key}/earned")
    require(earned == integer(field(actions, "earned_micro", key), f"{key}/earned_micro", 0),
            f"{key}/earned_micro", "Расходятся начисления")
    for name, value in (("slip_micro", slip), ("fees_micro", fees)):
        require(integer(field(day, name, key), f"{key}/{name}", 0) == value, f"{key}/{name}",
                "Денежная величина расходится с исполнениями")
    require(after["nav_micro"] - before["nav_micro"] == movement + earned - fees - slip,
            f"{key}/nav_micro", "Изменение NAV не сходится до микро-USD")
    report = field(day, "decomposition", key)
    for name, value in (("previous_nav_micro", before["nav_micro"]), ("price_move_micro", movement),
                        ("earned_micro", earned)):
        require(integer(field(report, name, key), f"{key}/decomposition/{name}") == value,
                f"{key}/decomposition/{name}", "Разложение дневного адаптера расходится со строками")
    check_decision_account(account, field(day, "decision_account", key), when in calendar.signals,
                           f"{key}/decision_account")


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
        require(model in MODELS, "model", "Книга вне R97")
        require(field(case, "label", "case") == "SYNTHETIC" and case.get("synthetic", True) is True,
                "case/label", "Допустим только вымышленный вход R93")
        trading, windows = calendar_grid(calendar, year)
        settlement = ledger.Calendar(year, calendar)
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
                for field_name in ("nav_micro", "stock", "marks_cents", "unsettled"):
                    require(field(signal_account, field_name, "decide/account") == account[field_name],
                            f"decide/account/{field_name}", "Отличается от собственного закрытия")
                month = field(signals, signal, "signals")
                require((field(month, "next_session", f"signals/{signal}"),
                         field(month, "end", f"signals/{signal}")) == windows[signal],
                        f"signals/{signal}", "Сигнал не совпал с календарем")
                active = field(month, "active", f"signals/{signal}")
                marks = field(month, "marks_cents", f"signals/{signal}")
                require(isinstance(active, list) and isinstance(marks, dict), f"signals/{signal}",
                        "Неверная форма состава или оценок сигнала")
                check_codes(active, f"signals/{signal}/active")
                check_codes(marks, f"signals/{signal}/marks_cents")
                prior_step = path["days"][-1] if path["days"] else None
                check_signal_marks(month, prior_step, signal)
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
                check_codes(targets, "decide/targets")
                stop_op = "packet"
                packet = {key: request[key] for key in ("synthetic", "year", "model", "signal", "date",
                                                        "account", "active", "marks_cents", "next_session")}
                packet = reply(call, dict(packet, op="packet", targets=targets))
                orders = field(packet, "orders", "packet")
                require(isinstance(orders, list), "packet/orders", "Ожидается список подач")
                reserve = integer(field(packet, "reserve_micro", "packet"), "packet/reserve_micro", 0)
                check_codes((field(order, "security_id", "order") for order in orders), "packet/orders")

            stop_date, stop_op = when, "observation"
            observation = field(sessions, when, "sessions")
            key = f"sessions/{when}"
            require(field(observation, "signal", key) == signal, f"{key}/signal",
                    "Срез относится к другому окну")
            ids = field(observation, "ids", key)
            events = field(observation, "events", key)
            coverage = coverage_for(ids, events, key)
            check_codes(ids, f"{key}/ids")
            day_request = dict(synthetic=True, year=year, model=model, signal=signal,
                               date=when, calendar=calendar, account=account)
            stop_op = "rights"
            actions = reply(call, dict(day_request, op="rights", ids=ids, events=events, coverage=coverage))
            stop_op = "close"
            necessary = set(field(account, "stock", "account"))
            for order in orders:
                code = field(order, "security_id", "order")
                necessary.add(code)
            quotes = field(observation, "prices_cents", key)
            require(isinstance(quotes, dict), f"{key}/prices_cents", "Ожидается словарь цен")
            check_codes(quotes, f"{key}/prices_cents")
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
            verify_day(account, step, settlement)
            path["days"].append(deepcopy(step))
            account = next_account
    except Rejected as error:
        path.update(status=error.status, issues=error.issues, stop_date=stop_date, stop_op=stop_op)
    except ledger.Blocked as error:
        issue = {"key": error.key, "reason": error.reason}
        path.update(status=error.status, issues=[issue], stop_date=stop_date, stop_op=stop_op)
    return path
