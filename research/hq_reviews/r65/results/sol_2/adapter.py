import csv
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from fractions import Fraction


CENT = 10_000
USD = 1_000_000
BOOKS = ("B", "H", "M")
PARTS = ("initial", "target", "cash_cut", "rejection", "fee_effect")
REALIZED = ("old_actual", "new_actual", "fee_effect")


@dataclass(frozen=True)
class Amount:
    known: int | Fraction | Decimal = 0
    terms: tuple[tuple[str, int | Fraction | Decimal], ...] = ()

    def __add__(self, other):
        coeff = dict(self.terms)
        for key, weight in other.terms:
            coeff[key] = coeff[key] + weight if key in coeff else weight
        return Amount(self.known + other.known, tuple(sorted((k, v) for k, v in coeff.items() if v)))

    def __sub__(self, other):
        return self + other.scale(-1)

    def scale(self, quantity):
        if not quantity:
            return Amount()
        return Amount(self.known * quantity, tuple((k, weight * quantity) for k, weight in self.terms))

    @property
    def value(self):
        return None if self.terms else self.known


def total(values):
    return sum(values, start=Amount())


def unknown_micros(key):
    return Amount(0, ((key, 1),))


def asset_parts(held, goal, order, fill, mark, execution, close, right_on_execution, right_after, fee):
    """Вклады в USD × 10⁶, включая коэффициенты неизвестных входов"""
    y = close - mark + right_on_execution + right_after
    x = close - execution + right_after
    target = goal - held
    pieces = {
        "initial": y.scale(held),
        "target": x.scale(target),
        "cash_cut": x.scale(order - target),
        "rejection": x.scale(fill - order),
        "fee_effect": Amount(-fee),
        "old_actual": y.scale(held) + x.scale(min(fill, 0)),
        "new_actual": x.scale(max(fill, 0)),
    }
    return pieces


class EvidenceError(ValueError):
    def __init__(self, key, reason, status="STOP"):
        super().__init__(reason)
        self.issue = {"key": key, "reason": reason, "status": status}


def require(condition, key, reason, status="STOP"):
    if not condition:
        raise EvidenceError(key, reason, status)


def indexed(path, *fields):
    data = {}
    try:
        with path.open(encoding="utf-8", newline="") as file:
            source = csv.DictReader(file)
            require(set(fields) <= set(source.fieldnames or ()), path.name, "Нет полей ключа", "UNKNOWN")
            for row in source:
                parts = tuple(row[k] for k in fields)
                key = "/".join((path.name, *parts))
                require(all(parts) and parts not in data, key, "Пустой или повторный ключ")
                require(None not in row and all(v is not None for v in row.values()), key, "Неполная строка CSV")
                data[parts] = row
    except FileNotFoundError as error:
        raise EvidenceError(path.name, "Отсутствует закрепленная таблица", "UNKNOWN") from error
    return data


def integer(row, field, key, minimum=None):
    raw = row.get(field)
    if raw in (None, "", "UNKNOWN"):
        raise EvidenceError(key + "/" + field, "Нет числового значения", "UNKNOWN")
    try:
        value = int(raw)
    except ValueError as error:
        raise EvidenceError(key + "/" + field, "Ожидается целое число") from error
    require(minimum is None or value >= minimum, key + "/" + field, "Значение ниже допустимого")
    return value


def rate(row, key):
    if row is None or row.get("usability") in ("STOP", "UNKNOWN"):
        return unknown_micros(key)
    require(row.get("usability") == "CONDITIONAL" and row.get("event_type") == "dividends",
            key, "Неподдерживаемый тип права")
    raw = row.get("cash_per_share_usd")
    if raw in (None, "", "UNKNOWN"):
        return unknown_micros(key)
    try:
        micros = Decimal(raw) * USD
        valid = micros.is_finite() and micros >= 0 and micros == micros.to_integral_value()
    except ArithmeticError as error:
        raise EvidenceError(key, "Неверная ставка права") from error
    require(valid, key, "Ставка не представима целым числом микродолларов")
    return Amount(int(micros))


def money_fields(amounts, primary=PARTS):
    unresolved = [k for k in primary if amounts[k].terms]
    coupled = total(amounts[k] for k in unresolved)
    net = total(amounts[k] for k in primary)
    return {
        **{k + "_micro": v.value for k, v in amounts.items()},
        **{k + "_known_micro": v.known for k, v in amounts.items() if v.terms},
        "unresolved": {k: dict(v.terms) for k, v in amounts.items() if v.terms},
        "coupled_members": unresolved,
        "coupled_micro": coupled.value if unresolved else None,
        "net_micro": net.value,
        "net_known_micro": net.known,
        "net_terms": dict(net.terms),
    }


def calendar(before, daily):
    signals = sorted({s for _, s, _ in before})
    dates = sorted({d for _, d in daily})
    require(bool(signals and dates), "calendar", "Нет сигналов или оценок", "UNKNOWN")
    require(all(date.fromisoformat(d).isoformat() == d for d in dates + signals), "calendar", "Неверная дата")
    require({m for m, _ in daily} == set(BOOKS), "daily/model", "Нужны три самостоятельных счета")
    require(set(daily) == {(m, d) for m in BOOKS for d in dates}, "daily/date", "Календари счетов расходятся", "UNKNOWN")
    require(set(signals) < set(dates) and signals[0] == dates[0] and signals[-1] < dates[-1],
            "calendar/signal", "Сигнал за пределами завершенных оценок")
    for signal, end in zip(signals, signals[1:] + dates[-1:], strict=True):
        days = [d for d in dates if signal < d <= end]
        yield signal, days


def inspect_daily(daily, positions, events):
    caps, earned = {}, defaultdict(int)
    for (model, day, sid, origin, action), row in events.items():
        key = "/".join(("fixed/events", model, day, sid, origin))
        require((model, day) in daily and (model, origin) in daily and origin <= day,
                key, "Дата события вне сохраненного счета")
        if action == "EARN":
            require(day == origin, key, "Начисление записано за другой день")
            earned[model, day] += integer(row, "amount_micro", key, 0)
        elif action == "NO_HOLDING_UNKNOWN_TERMS":
            require(day == origin and row.get("amount_micro") == "UNKNOWN", key, "Неверный статус права")
        else:
            require(action == "PAY_AFTER_TRADE", key, "Неизвестный тип записи счета")
    previous = {}
    for (model, day), row in sorted(daily.items()):
        key = f"fixed/daily/{model}/{day}"
        cap = integer(row, "nav", key, 1)
        cash = integer(row, "cash", key, 0)
        equity = sum(q * cents * CENT for q, cents in positions.get((model, day), {}).values())
        require(equity == integer(row, "equity", key, 0), key + "/equity", "Позиции расходятся с оценкой")
        require(cash + equity + integer(row, "pending", key, 0) + integer(row, "rights", key, 0) == cap,
                key + "/nav", "Нарушена сумма баланса")
        rights = integer(row, "earned", key, 0)
        require(rights == earned[model, day], key + "/earned", "Начисления расходятся с журналом событий")
        if model in previous:
            flow = integer(row, "price", key) + rights - integer(row, "fee", key, 0)
            require(flow == cap - previous[model], key + "/nav", "Нарушено дневное тождество")
        previous[model] = cap
        caps[model, day] = cap, cash
    return caps


def read_positions(fixed, daily):
    positions = defaultdict(dict)
    for (model, day, sid), row in indexed(fixed / "positions.csv", "model", "date", "security_id").items():
        key = f"fixed/positions/{model}/{day}/{sid}"
        require((model, day) in daily, key, "Позиция вне сохраненного счета")
        positions[model, day][sid] = integer(row, "shares", key, 1), integer(row, "cents", key, 1)
    return positions


def snapshot(before, orders, start):
    data, used_reserves = {}, set()
    nav, cash = start
    for (model, signal, sid), row in before.items():
        key = f"before/{model}/{signal}/{sid}"
        require((integer(row, "nav_micro", key, 1), integer(row, "cash_micro", key, 0)) == (nav, cash),
                key, "Начальный NAV или касса расходятся с сохраненным счетом")
        used_reserves.add(integer(row, "reserve_micro", key, 0))
        held = integer(row, "held", key, 0)
        goal = integer(row, "goal", key, 0)
        order = integer(row, "order", key)
        target = goal - held
        require(min(0, target) <= order <= max(0, target), key + "/order", "Подача вне целевого изменения")
        trade = orders.get(sid)
        if order:
            require(trade is not None, f"orders/{model}/{signal}/{sid}", "Нет сохраненной подачи", "UNKNOWN")
            limit, fill, fee = trade
            require(limit == integer(row, "limit_cents", key, 1), key + "/limit", "Подменен сохраненный лимит")
        else:
            require(not row.get("limit_cents") and trade is None, key + "/order", "Есть сделка при нулевой подаче")
            fill, fee = 0, 0
        data[sid] = (held, goal, order, fill, fee, integer(row, "mark_cents", key, 1))
    require(len(used_reserves) == 1, "before/reserve_micro", "В пакете несколько резервов или нет строк")
    return data


def order_slice(orders, signal, execution, keys, prices):
    selected = defaultdict(dict)
    for (model, s, sid), row in orders.items():
        if s != signal:
            continue
        key = f"orders/{model}/{s}/{sid}"
        require((model, s, sid) in keys and row["date"] == execution, key, "Подача вне сохраненного пакета или даты")
        order = integer(row, "order", key)
        require(order == integer(keys[model, s, sid], "order", key), key, "Поданная величина расходится с сигналом")
        limit = integer(row, "limit_cents", key, 1)
        close = integer(row, "close_cents", key, 1)
        fill = integer(row, "fill", key)
        fee = integer(row, "fee_micro", key, 0)
        require(bool(order) and min(order, 0) <= fill <= max(order, 0) and (not fill or (close - limit) * order <= 0),
                key, "Исполнение вне поданного количества или лимита")
        require(fee == 3 * close * abs(fill), key + "/fee_micro", "Комиссия расходится с исполнением")
        after = prices.get((s, sid, "execution"))
        require(after is None or not after.get("close_cents") or
                integer(after, "close_cents", key, 1) == close, key + "/close", "Цена исполнения расходится с панелью")
        selected[model][sid] = limit, fill, fee
    return selected


def quote(prices, signal, sid, point, when):
    key = f"after/{signal}/{sid}/{point}"
    row = prices.get((signal, sid, point))
    if row is None:
        return unknown_micros(key)
    require(row.get("date") == when, key, "Оценка относится к другой дате")
    if row.get("close_cents") in (None, "", "UNKNOWN"):
        return unknown_micros(key)
    return Amount(CENT * integer(row, "close_cents", key, 1))


def additions(panel, fixed, signal, days, assets):
    start, end = days[0], days[-1]
    resolved = defaultdict(dict)
    excluded = set()
    for (s, day, sid), row in panel.items():
        if s != signal:
            continue
        require(day in days and sid in assets, f"events/{s}/{day}/{sid}", "Событие за границей окна или выпусков")
        resolved[sid][day] = rate(row, f"events/{day}/{sid}")
    fixed_earned = {}
    for (model, day, sid, origin, action), row in fixed.items():
        if action == "PAY_AFTER_TRADE" or not start <= origin <= end:
            continue
        key = f"fixed/events/{model}/{day}/{sid}"
        amount = integer(row, "amount_micro", key, 0) if action == "EARN" else None
        if sid not in assets:
            require(amount in (None, 0), key, "Положительное право по выпуску вне состава")
            if amount is None:
                excluded.add((origin, sid))
            continue
        require((model, sid, origin) not in fixed_earned, key, "Две записи начисления на право")
        fixed_earned[model, sid, origin] = amount
        if origin not in resolved[sid]:
            resolved[sid][origin] = unknown_micros(f"events/{origin}/{sid}")
    return resolved, fixed_earned, excluded


def reconcile_positions(model, signal, days, snapshot, positions):
    opened = {sid: (q, cents) for sid, (q, _, _, _, _, cents) in snapshot.items() if q}
    require(opened == positions.get((model, signal), {}), f"positions/{model}/{signal}", "Входящие позиции не совпали")
    after = {sid: q + fill for sid, (q, _, _, fill, _, _) in snapshot.items() if q + fill}
    for day in days:
        actual = {sid: q for sid, (q, _) in positions.get((model, day), {}).items()}
        require(after == actual, f"positions/{model}/{day}", "Количество не совпало с сохраненными исполнениями")


def book_interval(model, signal, days, snapshot, prices, rates, earned, positions):
    assets = []
    execution, end = days[0], days[-1]
    reconcile_positions(model, signal, days, snapshot, positions)
    for sid, (q, goal, order, fill, fee, cents) in sorted(snapshot.items()):
        x = quote(prices, signal, sid, "execution", execution)
        y = quote(prices, signal, sid, "end", end)
        for day, mark in ((execution, x), (end, y)):
            held_quote = positions.get((model, day), {}).get(sid)
            require(not held_quote or mark.terms or held_quote[1] * CENT == mark.value,
                    f"after/{model}/{day}/{sid}", "Отметка расходится с сохраненной позицией")
        grants = rates.get(sid, {})
        for day, amount in grants.items():
            held = q if day == execution else q + fill
            expected = amount.scale(held)
            observed = earned.get((model, sid, day), 0)
            require(observed is not None or not held, f"fixed/events/{model}/{day}/{sid}",
                    "Отмечено отсутствие позиции при положительном остатке")
            require(expected.value is None or expected.value == (0 if observed is None else observed),
                    f"fixed/events/{model}/{day}/{sid}", "Начисление расходится с остатком до исполнения")
        pieces = asset_parts(q, goal, order, fill, Amount(cents * CENT), x, y,
                             grants.get(execution, Amount()), total(v for day, v in grants.items() if day > execution), fee)
        require(total(pieces[k] for k in PARTS) == total(pieces[k] for k in REALIZED),
                f"identity/{model}/{signal}/{sid}", "Раскладки дают разные суммы")
        assets.append({"model": model, "signal": signal, "security_id": sid, "held": q, "goal": goal,
                       "order": order, "fill": fill, "mark_cents": cents, "execution_cents": x.value // CENT if not x.terms else None,
                       "end_cents": y.value // CENT if not y.terms else None, **money_fields(pieces)})
    return assets


def amount_from(row, part):
    if row[part + "_micro"] is not None:
        return Amount(row[part + "_micro"])
    return Amount(row[part + "_known_micro"], tuple(sorted(row["unresolved"][part].items())))


def analyze(folder, fixed):
    """Разбирает только переданные сохраненные данные, включая неопределенные слагаемые"""
    rows, assets, source_issues = [], [], []
    try:
        before = indexed(folder / "before.csv", "model", "signal", "security_id")
        prices = indexed(folder / "after.csv", "signal", "security_id", "point")
        events = indexed(folder / "events.csv", "signal", "date", "security_id")
        daily = indexed(fixed / "daily.csv", "model", "date")
        orders = indexed(fixed / "orders.csv", "model", "signal", "security_id")
        ledger = indexed(fixed / "events.csv", "model", "date", "security_id", "origin", "action")
        positions = read_positions(fixed, daily)
        caps = inspect_daily(daily, positions, ledger)
        keys = {(s, sid) for m, s, sid in before}
        require(all(m in BOOKS for m, _, _ in before), "before/model", "Неизвестный счет")
        require(all((s, sid) in keys and point in ("execution", "end") for s, sid, point in prices),
                "after/keys", "Цена вне утвержденного множества ключей")
        require(all((s, sid) in keys for s, _, sid in events), "events/keys", "Право вне утвержденного множества ключей")
        require(orders.keys() <= before.keys(), "orders/keys", "Сохраненная заявка отсутствует в пакете")
        for signal, days in calendar(before, daily):
            step = {key: row for key, row in before.items() if key[1] == signal}
            marks = {}
            for (model, s, sid), row in step.items():
                cents = integer(row, "mark_cents", f"before/{model}/{s}/{sid}", 1)
                require(marks.setdefault(sid, cents) == cents, f"before/{s}/{sid}/mark", "Расходятся цены сигнала")
            by_model = order_slice(orders, signal, days[0], step, prices)
            rates, granted, zeros = additions(events, ledger, signal, days, marks)
            end = days[-1]
            for sid, dates in rates.items():
                source_issues.extend({"key": key, "status": "UNKNOWN", "source_status": "STOP",
                                      "reason": "Ставка права неизвестна"} for value in dates.values()
                                     for key, _ in value.terms)
            source_issues.extend({"key": f"fixed/events/{when}/{sid}", "status": "UNKNOWN",
                                  "reason": "Нулевое количество по всем счетам, выпуск вне объединения"}
                                 for when, sid in sorted(zeros))
            for model in BOOKS:
                one_book = {key: row for key, row in step.items() if key[0] == model}
                require(bool(one_book), f"before/{model}/{signal}", "Не найден пакет", "UNKNOWN")
                snap = snapshot(one_book, by_model[model], caps[model, signal])
                breakdown = book_interval(model, signal, days, snap, prices, rates, granted, positions)
                amounts = {p: total(amount_from(row, p) for row in breakdown) for p in (*PARTS, *REALIZED[:2])}
                monthly = money_fields(amounts)
                nav_s, nav_t = caps[model, signal][0], caps[model, end][0]
                net = nav_t - nav_s
                require(monthly["net_micro"] is None or monthly["net_micro"] == net,
                        f"nav/{model}/{signal}/{end}", "Вклады не замкнулись на изменении NAV")
                recorded_fee = sum(integer(daily[model, day], "fee", f"daily/{model}/{day}", 0) for day in days)
                require(recorded_fee == -amounts["fee_effect"].known,
                        f"fees/{model}/{signal}", "Комиссии не совпали с дневным рядом")
                assets.extend(breakdown)
                rows.append({"model": model, "signal": signal, "execution": days[0], "end": end,
                             "transitions": len(days), "nav_initial_micro": nav_s,
                             "nav_end_micro": nav_t, "observed_net_micro": net, **monthly})
    except EvidenceError as error:
        return {"status": error.issue["status"], "issues": [*source_issues, error.issue], "rows": rows, "assets": assets}
    except (ValueError, KeyError) as error:
        issue = {"key": "input/schema", "reason": str(error), "status": "STOP"}
        return {"status": "STOP", "issues": [*source_issues, issue], "rows": rows, "assets": assets}
    unresolved = sorted({key for row in assets for terms in row["unresolved"].values() for key in terms})
    issues = [*source_issues, *({"key": key, "status": "UNKNOWN", "reason": "Вклад зависит от неизвестного входа"}
                               for key in unresolved if key not in {x["key"] for x in source_issues})]
    return {"status": "UNKNOWN" if unresolved else "OK", "issues": issues, "rows": rows, "assets": assets}
