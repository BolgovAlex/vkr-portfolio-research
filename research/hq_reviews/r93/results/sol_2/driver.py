"""Дневной цикл с kit R93 и раздельное сравнение H, B и M"""

from copy import deepcopy
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys

from capital_gap import HistoryError, compare_history


HERE = Path(__file__).resolve().parents[2]


def load_code(name, path, expected):
    if sha256(path.read_bytes()).hexdigest() != expected:
        raise ImportError(f"Контроль кода не пройден для {path.name}")
    spec = spec_from_file_location(name, path)
    module = module_from_spec(spec)
    sys.modules[name] = module
    sys.path.insert(0, str(path.parent))
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(name, None)
        raise
    finally:
        sys.path.pop(0)
    return module


kit = load_code("_r93_sol2_kit", HERE / "kit.py",
                "bf141d73464a3b416e556e23a1e6ec8184f9573c9f7a7abefc091ff023e04b68")
_previous = load_code("_r93_sol2_r92", HERE.parent / "r92/results/sol_2/driver.py",
                      "cebf36ab9d73c00f13cbc05dfe668fd7e457f31aa5fbd134c1c86414e60ad33b")
from _r93_sol2_r92 import (
    CENT_MICRO, MODELS, START_NAV, Rejected, available_through, balance, calendar_grid, check_account_identity,
    check_signal_marks, coverage_for, field, indexed, integer, reply, require, revalue,
)

PAIRS = (("H", "M"), ("H", "B"), ("B", "M"))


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
        require(model in MODELS, "model", "Книга вне R93")
        require(field(case, "label", "case") == "SYNTHETIC", "case/label",
                "Допустим только вымышленный вход R93")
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
                for field_name in ("nav_micro", "stock", "marks_cents", "unsettled"):
                    require(field(signal_account, field_name, "decide/account") == account[field_name],
                            f"decide/account/{field_name}", "Отличается от собственного закрытия")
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


def cash_anchor(path, day, model):
    account = check_account_identity(field(path, "initial", model), model, day, f"{model}/initial")
    amounts = balance(account, f"{model}/initial")
    require(amounts["nav_micro"] == amounts["cash_micro"] == START_NAV
            and not any(account[key] for key in ("stock", "unsettled", "rights"))
            and amounts["paid_at_close_micro"] == 0, f"{model}/initial", "Неисходное состояние")
    return amounts["nav_micro"]


def rights_map(account, actions, key):
    """Сравнение прав по выпуску, дате возникновения и сроку"""
    result = {}
    for kind, source, column in (("open", account, "rights"), ("earned", actions, "earned"), ("paid", actions, "paid")):
        entries = field(source, column, key)
        require(isinstance(entries, list), f"{key}/{kind}", "Ожидается список прав")
        grouped = {}
        for row in entries:
            labels = tuple(field(row, name, key) for name in ("security_id", "origin", "planned"))
            require(all(isinstance(value, str) and value for value in labels), f"{key}/{kind}", "Неверный ключ права")
            require(labels not in grouped, f"{key}/{kind}", "Повтор права")
            grouped[labels] = integer(field(row, "amount_micro", key), f"{key}/{kind}", 0)
        result[kind] = grouped
    return result


def history_rows(path, book, count, windows):
    by_open = {first: signal for signal, (first, _) in windows.items()}
    for step, totals in zip(path["days"][:count], book["daily"], strict=True):
        when = step["date"]
        key = f"{path['model']}/{when}"
        account = step["day"]["account"]
        decision = field(step, "decision", key)
        targets = None
        if when in by_open:
            require(decision is not None, f"{key}/decision", "Нет принятой цели", "UNKNOWN")
            require(field(decision, "status", key) == "OK", f"{key}/decision", "Цель не подтверждена")
            raw = field(decision, "targets", key)
            require(isinstance(raw, dict), f"{key}/targets", "Ожидается словарь целей")
            targets = {code: integer(field(row, "shares", key), f"{key}/targets/{code}", 0)
                       for code, row in raw.items()}
        else:
            require(decision is None, f"{key}/decision", "Решение на дате без подачи")
        orders = {}
        for code, row in indexed(field(step, "orders", key), f"{key}/orders").items():
            terms = (integer(field(row, "change", key), f"{key}/orders/{code}"),
                     integer(field(row, "limit_cents", key), f"{key}/orders/{code}/limit", 1),
                     field(row, "required_exit", key))
            orders[code] = terms
        actions = field(step, "actions", key)
        yield dict(date=when, signal=step["signal"], stock=account["stock"], targets=targets,
                   orders=orders, rights=rights_map(account, actions, key),
                   free_cash_micro=totals["free_cash_micro"], nav_micro=totals["nav_micro"],
                   earned_micro=totals["earned_micro"], negative_fees_micro=totals["fees_micro"],
                   price_move_micro=totals["price_move_micro"])


def compare(paths):
    """Дополнить R92 хронологией и накопленными разностями до общей даты"""
    result = _previous.compare(paths)
    if "transitions" not in result:
        return result
    try:
        count = result["transitions"]
        trading, windows = calendar_grid(paths["H"]["calendar"], result["year"])
        start, first_close = trading[:2]
        second_signal = list(windows)[1]
        anchors = {name: cash_anchor(paths[name], start, name) for name in MODELS}
        result["initial_nav_differences_micro"] = {f"{a}-{b}": anchors[a] - anchors[b] for a, b in PAIRS}
        if count == 0:
            return result
        entries = {name: list(history_rows(paths[name], result["books"][name], count, windows)) for name in MODELS}
        for left, right in PAIRS:
            pair = f"{left}-{right}"
            history = compare_history(result["year"], pair, entries[left], entries[right], initial_date=start,
                                      first_close=first_close, second_signal=second_signal,
                                      initial_gap=anchors[left] - anchors[right])
            require(history["rows"][-1]["nav_diff_micro"] == result["pairs"][pair]["nav_diff_micro"],
                    pair, "Итог хронологии расходится со сравнением R92")
            result["pairs"][pair]["history"] = history
        return result
    except Rejected as error:
        return dict(status=error.status, year=result["year"], limits=result["limits"], issues=error.issues)
    except HistoryError as error:
        return dict(status="STOP", year=result["year"], limits=result["limits"],
                    issues=[dict(key=error.key, reason=str(error))])
