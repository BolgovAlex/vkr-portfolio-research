"""Дневной цикл R84 и сравнение подтвержденных префиксов"""

from copy import deepcopy
from datetime import date
from decimal import Decimal, localcontext
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path


MODELS = ("H", "B", "M")
PAIRS = (("H", "B"), ("H", "M"), ("B", "M"))
START_NAV = 100_000_000_000
CENT_MICRO = 10_000
BP = 10_000

_spec = spec_from_file_location("r84_sol2_kit", Path(__file__).resolve().parents[2] / "kit.py")
kit = module_from_spec(_spec)
_spec.loader.exec_module(kit)


class Rejected(Exception):
    def __init__(self, status, issues):
        self.status = status
        self.issues = issues


def require(condition, key, reason, status="STOP"):
    if not condition:
        raise Rejected(status, [{"key": key, "reason": reason}])


def field(obj, name, key):
    require(isinstance(obj, dict), key, "Ожидается объект")
    require(name in obj, f"{key}/{name}", "Нет обязательного поля", "UNKNOWN")
    return obj[name]


def integer(value, key, minimum=None):
    require(type(value) is int and (minimum is None or value >= minimum), key,
            "Недопустимое целое значение")
    return value


def calendar_grid(calendar, year):
    """Только известные даты и признаки без доступа к наблюдениям"""
    require(year in ("2019", "2021"), "year", "Старт вне R84")
    start = f"{int(year) - 1}-12-31"
    require(isinstance(calendar, list), "calendar", "Ожидается список календаря")
    trading, signals = [], []
    previous = None
    for row in calendar:
        label = field(row, "date", "calendar")
        key = f"calendar/{label}"
        require(isinstance(label, str), key, "Ожидается дата ISO")
        try:
            when = date.fromisoformat(label)
        except ValueError:
            require(False, key, "Неверная дата ISO")
        require(when.isoformat() == label and field(row, "year", key) == year
                and (label == start or label[:4] == year), key, "Чужая дата календаря")
        if previous is not None:
            require(when > previous, key, "Повтор или перестановка даты")
            require((when - previous).days == 1, key, "Пропуск даты", "UNKNOWN")
        flags = tuple(field(row, flag, key) for flag in ("trading", "settlement", "signal"))
        require(all(flag in ("0", "1") for flag in flags), key, "Неверный календарный признак")
        if flags[0] == "1":
            trading.append(label)
        if flags[2] == "1":
            require(flags[0] == "1", key, "Сигнал вне торговой даты")
            signals.append(label)
        previous = when
    require(len(trading) == 253 and len(signals) == 12 and trading[0] == signals[0] == start
            and previous == date(int(year), 12, 31), "calendar", "Неполная сетка старта", "UNKNOWN")
    windows = {
        signal: (trading[trading.index(signal) + 1], end)
        for signal, end in zip(signals, [*signals[1:], trading[-1]], strict=True)
        if signal != trading[-1]
    }
    require(len(windows) == 12, "calendar/signal", "Сигнал без следующей сессии")
    return trading, windows


def available_through(case, trading):
    """Взять заданную границу или последнюю торговую дату года"""
    require(type(case.get("prefix", False)) is bool, "prefix", "Ожидается логический признак")
    if "through" not in case:
        require(not case.get("prefix") and "available_through" not in case,
                "through", "Для учебного префикса нужна явная граница through")
        return trading[-1]
    limit = case["through"]
    require(isinstance(limit, str) and limit in trading, "through", "Граница вне торговых дат")
    require(case.get("prefix", True), "prefix", "Признак префикса противоречит through")
    require(case.get("available_through", limit) == limit,
            "available_through", "Граница расходится с through")
    return limit


def reply(call, request):
    # Отдельная копия защищает принятый префикс от мутаций в обратном вызове
    answer = deepcopy(call(deepcopy(request)))
    op = request["op"]
    status = field(answer, "status", op)
    if status != "OK":
        require(status in ("STOP", "UNKNOWN"), op, "Неверный статус вызова")
        issues = field(answer, "issues", op)
        require(isinstance(issues, list) and bool(issues) and all(
            isinstance(item, dict) and isinstance(item.get("key"), str)
            and item["key"] and isinstance(item.get("reason"), str) and item["reason"]
            for item in issues
        ), op, "Отказ без ключа и причины")
        raise Rejected(status, issues)
    return answer


def check_account_identity(account, model, when, key):
    require(field(account, "model", key) == model and field(account, "date", key) == when,
            key, "Закрытие другой книги или даты")
    return account


def coverage_for(ids, events, key):
    require(isinstance(ids, list) and all(isinstance(code, str) and code for code in ids)
            and len(set(ids)) == len(ids), f"{key}/ids", "Неверные или повторные коды среза")
    require(isinstance(events, list), f"{key}/events", "Ожидается список событий")
    counts = dict.fromkeys(ids, 0)
    for event in events:
        code = field(event, "security_id", f"{key}/events")
        require(isinstance(code, str) and code in counts, f"{key}/events",
                "Событие по коду вне среза")
        counts[code] += 1
    return counts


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
        require(model in MODELS, "model", "Книга вне R84")
        require(field(case, "label", "case") == "SYNTHETIC", "case/label",
                "Допустим только вымышленный вход R84")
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
            prices = {code: quotes[code] for code in sorted(necessary) if code in quotes}
            close = reply(call, dict(day_request, op="close", orders=orders, prices_cents=prices))

            stop_op = "day"
            day = reply(call, dict(day_request, op="day", orders=orders, reserve_micro=reserve,
                                   actions=actions, close=close))
            next_account = check_account_identity(field(day, "account", "day"), model, when, "day/account")
            exits = field(day, "failed_exits", "day")
            require(isinstance(exits, list) and all(isinstance(code, str) and code for code in exits),
                    "day/failed_exits", "Неверный список обязательных выходов")
            failed_exits.update(exits)
            path["days"].append(deepcopy(dict(signal=signal, date=when, observation=observation,
                                              decision=decision, orders=orders, reserve_micro=reserve,
                                              actions=actions, close=close, day=day)))
            account = next_account
    except Rejected as error:
        path.update(status=error.status, issues=error.issues, stop_date=stop_date, stop_op=stop_op)
    return path


def money_sum(rows, key):
    require(isinstance(rows, list), key, "Ожидается список денежных записей")
    return sum(integer(field(row, "amount_micro", key), key, 0) for row in rows)


def balance(account, key):
    nav = integer(field(account, "nav_micro", key), f"{key}/nav_micro", 1)
    cash = integer(field(account, "cash_micro", key), f"{key}/cash_micro", 0)
    stock = field(account, "stock", key)
    marks = field(account, "marks_cents", key)
    require(isinstance(stock, dict) and isinstance(marks, dict), key, "Неверная оценка позиций")
    require(stock.keys() <= marks.keys(), f"{key}/marks_cents", "Нет отметки позиции", "UNKNOWN")
    require(stock.keys() == marks.keys(), f"{key}/marks_cents", "Лишняя отметка позиции")
    securities = CENT_MICRO * sum(
        integer(qty, f"{key}/stock/{code}", 1) * integer(marks[code], f"{key}/marks_cents/{code}", 1)
        for code, qty in stock.items()
    )
    rights = money_sum(field(account, "rights", key), f"{key}/rights")
    unsettled = money_sum(field(account, "unsettled", key), f"{key}/unsettled")
    posted = money_sum(account.get("paid_at_close", []), f"{key}/paid_at_close")
    require(cash >= posted and nav == cash + securities + rights + unsettled,
            f"{key}/nav_micro", "Не сходятся компоненты NAV")
    return dict(nav_micro=nav, securities_micro=securities, cash_micro=cash,
                free_cash_micro=cash - posted, paid_at_close_micro=posted,
                rights_micro=rights, unsettled_micro=unsettled)


def log_coefficient(before, after):
    """Коэффициент в натуральном логарифме на один микро-USD"""
    if before == after:
        return Decimal(1) / before
    return (Decimal(after) / before).ln() / (after - before)


def summarize_book(path, count):
    model = path["model"]
    previous = path["initial"]
    initial = balance(previous, f"{model}/initial")
    start = initial["nav_micro"]
    require(start == initial["cash_micro"] == START_NAV
            and not any(previous[key] for key in ("stock", "rights", "unsettled"))
            and initial["paid_at_close_micro"] == 0, f"{model}/initial", "Неисходный остаток")
    peak_value, peak_date = start, previous["date"]
    loss, peak, trough = Decimal(0), peak_date, peak_date
    totals = dict(earned=0, fees=0, price_move=0)
    nominal = 0
    contributions = dict.fromkeys(totals, Decimal(0))
    daily = []
    before = start
    for step in path["days"][:count]:
        when = step["date"]
        key = f"{model}/{when}"
        day = field(step, "day", key)
        account = check_account_identity(field(day, "account", key), model, when, key)
        boundary = balance(account, key)
        after = boundary["nav_micro"]
        actions = field(step, "actions", key)
        earned = money_sum(field(actions, "earned", key), f"{key}/earned")
        require(earned == integer(field(actions, "earned_micro", key), f"{key}/earned_micro", 0),
                f"{key}/earned_micro", "Начисления расходятся со строками")
        close = field(step, "close", key)
        fills = field(close, "fills", key)
        require(isinstance(fills, list), f"{key}/fills", "Ожидается список исполнений")
        fees, gross = 0, 0
        for fill in fills:
            qty = integer(field(fill, "filled", key), f"{key}/filled")
            price = integer(field(fill, "price_cents", key), f"{key}/price_cents", 1)
            gross += abs(qty) * price * CENT_MICRO
            fees += integer(field(fill, "fee_micro", key), f"{key}/fee_micro", 0)
        require(fees == integer(field(day, "fees_micro", key), f"{key}/fees_micro", 0),
                f"{key}/fees_micro", "Комиссия расходится с исполнениями")
        prices = field(close, "prices_cents", key)
        require(isinstance(prices, dict), f"{key}/prices_cents", "Ожидается словарь цен")
        move = CENT_MICRO * sum(
            qty * (integer(field(prices, code, f"{key}/prices_cents"), f"{key}/prices_cents/{code}", 1)
                   - previous["marks_cents"][code])
            for code, qty in previous["stock"].items()
        )
        components = dict(earned=earned, fees=-fees, price_move=move)
        require(after - before == sum(components.values()), f"{key}/nav_micro",
                "Изменение NAV не сходится до микро-USD")
        coefficient = log_coefficient(before, after)
        day_log = {name: coefficient * value * BP for name, value in components.items()}
        for name, value in components.items():
            totals[name] += value
            contributions[name] += day_log[name]
        nominal += gross
        if after > peak_value:
            peak_value, peak_date = after, when
        drawdown = Decimal(peak_value - after) / peak_value * BP
        if drawdown > loss:
            loss, peak, trough = drawdown, peak_date, when
        daily.append(dict(date=when, **boundary, before_nav_micro=before, gross_micro=gross,
                          **{f"{name}_micro": value for name, value in components.items()},
                          **{f"{name}_log_bp": float(value) for name, value in day_log.items()}))
        before, previous = after, account
    final = balance(previous, f"{model}/boundary")
    log_growth = (Decimal(final["nav_micro"]) / start).ln() * BP
    require(abs(log_growth - sum(contributions.values())) < Decimal("1e-36"),
            f"{model}/log_growth", "Логарифмические вклады не сошлись")
    result = dict(final, initial_nav_micro=start, executed_nominal_micro=nominal,
                  turnover_bp=float(Decimal(nominal) / start * BP),
                  max_drawdown_bp=float(loss), peak_date=peak, trough_date=trough,
                  log_growth_bp=float(log_growth), accounting_micro=totals,
                  attribution_bp={name: float(value) for name, value in contributions.items()})
    return result, log_growth, contributions, daily


def compare(paths):
    """Сравнить H, B и M на одной непрерывной границе своего старта"""
    try:
        require(isinstance(paths, dict) and paths.keys() == set(MODELS), "paths", "Требуются H, B и M")
        year = field(paths["H"], "year", "H")
        calendar = field(paths["H"], "calendar", "H")
        trading, windows = calendar_grid(calendar, year)
        owners = {}
        signal = trading[0]
        for when in trading[1:]:
            owners[when] = signal
            if when in windows:
                signal = when
        lengths = {}
        limits = {}
        for model in MODELS:
            path = paths[model]
            require(field(path, "year", model) == year and field(path, "model", model) == model
                    and field(path, "calendar", model) == calendar, model, "Разные старты или календари")
            check_account_identity(field(path, "initial", model), model, trading[0], f"{model}/initial")
            status = field(path, "status", model)
            require(status in ("OK", "STOP", "UNKNOWN"), f"{model}/status", "Неверный статус пути")
            rows = field(path, "days", model)
            require(isinstance(rows, list) and len(rows) <= 252, f"{model}/days", "Неверная длина пути")
            for step, expected in zip(rows, trading[1:]):
                require(field(step, "date", model) == expected
                        and field(step, "signal", model) == owners[expected],
                        f"{model}/{expected}", "Путь не является непрерывным префиксом")
                require(field(field(step, "day", model), "status", model) == "OK",
                        f"{model}/{expected}", "День без подтверждения")
            if status == "OK" and len(rows) < 252:
                require(path.get("prefix") is True and path.get("available_through") == trading[len(rows)],
                        f"{model}/prefix", "Недостающие дни без объявленной границы", "UNKNOWN")
            lengths[model] = len(rows)
            limits[model] = {
                "status": status, "last_date": trading[len(rows)],
                "stop_date": path.get("stop_date"), "stop_op": path.get("stop_op"),
                "issues": field(path, "issues", model),
            }
        count = min(lengths.values())
        result = dict(year=year, status="OK", last_date=trading[count], transitions=count,
                      limits=limits, books={}, pairs={}, issues=[])
        if count == 0:
            result.update(status="UNKNOWN", issues=[
                {"key": "days", "reason": "Нет общего подтвержденного перехода"}
            ])
            return result
        with localcontext(prec=50):
            growth, attribution = {}, {}
            for model in MODELS:
                book, growth[model], attribution[model], daily = summarize_book(paths[model], count)
                result["books"][model] = dict(book, daily=daily)
            for left, right in PAIRS:
                a, b = result["books"][left], result["books"][right]
                result["pairs"][f"{left}-{right}"] = dict(
                    log_diff_bp=float(growth[left] - growth[right]),
                    nav_diff_micro=a["nav_micro"] - b["nav_micro"],
                    initial_linear_diff_bp=float(Decimal(a["nav_micro"] - b["nav_micro"]) / START_NAV * BP),
                    attribution_bp={name: float(value - attribution[right][name])
                                    for name, value in attribution[left].items()},
                )
        return result
    except Rejected as error:
        return {"status": error.status, "issues": error.issues}
