"""Проводки, оценка и отображение учебного счета R175"""

from fractions import Fraction

from r175 import feed


_STATE = {"cash", "qty", "due", "paid", "fees"}
_FILL = {"id", "name", "qty", "price", "fee"}


def _nonnegative(value):
    return type(value) is int and value >= 0


def _identifier(value):
    return isinstance(value, str) and bool(value)


def _check_state(state):
    feed.require(isinstance(state, dict) and state.keys() == _STATE, "Поля счета")
    cash, qty, due, paid, fees = (state[k] for k in ("cash", "qty", "due", "paid", "fees"))
    feed.require(
        _nonnegative(cash) and _nonnegative(fees)
        and isinstance(qty, dict) and qty.keys() == set(feed.NAMES)
        and all(_nonnegative(q) for q in qty.values()),
        "Деньги, позиции и комиссия",
    )
    feed.require(
        isinstance(due, dict) and all(_identifier(k) and _nonnegative(v) for k, v in due.items())
        and isinstance(paid, list) and all(_identifier(k) for k in paid)
        and len(set(paid)) == len(paid) and set(paid).isdisjoint(due),
        "Требования и зачисления",
    )


def book(state, fill):
    """Провести только подтвержденное количество"""
    _check_state(state)
    feed.require(isinstance(fill, dict) and fill.keys() == _FILL, "Поля исполнения")
    key, name, qty, price, fee = (fill[k] for k in ("id", "name", "qty", "price", "fee"))
    feed.require(
        _identifier(key) and name in feed.NAMES and type(qty) is int
        and type(price) is int and price > 0 and _nonnegative(fee),
        "Исполнение",
    )
    gross = abs(qty) * price * feed.CENT
    feed.require(fee == gross // 1_000, "Комиссия 10 б.п. на исполненный номинал")

    cash, held, due = state["cash"], state["qty"].copy(), state["due"].copy()
    if qty > 0:
        feed.require(cash >= gross + fee, "Свободная касса")
        cash -= gross + fee
    elif qty < 0:
        feed.require(held[name] >= -qty, "Фактический остаток")
        feed.require(key not in due and key not in state["paid"], "Повтор требования по продаже")
        due[key] = gross - fee
    held[name] += qty
    return dict(cash=cash, qty=held, due=due, paid=state["paid"].copy(), fees=state["fees"] + fee)


def _stock_values(qty, prices):
    values = {}
    for name, count in qty.items():
        if count:
            price = prices.get(name)
            feed.require(_nonnegative(price), "Нет отметки удерживаемой позиции")
            values[name] = count * price * feed.CENT
    return values


def nav(state, prices):
    """Деньги, акции и еще не зачисленные требования в миллионных USD"""
    _check_state(state)
    feed.require(isinstance(prices, dict), "Отметки")
    return state["cash"] + sum(state["due"].values()) + sum(_stock_values(state["qty"], prices).values())


def _usd(value):
    whole, micro = divmod(abs(value), feed.UNIT)
    sign = "-" if value < 0 else ""
    integer = f"{whole:,}".replace(",", " ")
    decimals = f"{micro:06d}".rstrip("0").ljust(2, "0")
    return f"{sign}{integer},{decimals} USD"


def _percent(value):
    return f"{value * 100:.2f}%".replace(".", ",")


def _trade_lines(row):
    intent, submitted, fill = (row[k] for k in ("intent", "submitted", "fill"))
    requested, sent, filled = abs(intent["qty"]), abs(submitted), abs(fill["qty"])
    buying = intent["qty"] > 0
    action = "Покупка" if buying else "Продажа"
    lines = [
        f"{action} {intent['name']} | заявка {requested}, подано {sent}, подтверждено {filled} акций",
        f"  Лимит {_usd(intent['limit'] * feed.CENT)} | цена котировки "
        f"{_usd(fill['price'] * feed.CENT)} | комиссия {_usd(fill['fee'])}",
    ]
    if sent < requested:
        reason = "свободная касса" if buying else "фактический остаток"
        lines.append(f"  Сокращение при подаче на {requested - sent} акций, причина - {reason}")
    if filled < sent:
        outside = fill["price"] > intent["limit"] if buying else fill["price"] < intent["limit"]
        reason = "цена за лимитом" if outside else "доступный объем"
        lines.append(f"  Отмена остатка {sent - filled} акций, причина - {reason}")
    if fill["qty"] < 0:
        claim = row["state"]["due"][fill["id"]]
        lines.append(f"  Возникло требование по продаже {intent['name']} на {_usd(claim)}")
    return lines


def _event_lines(row, previous_due, bought_in_month):
    label, state = row["label"], row["state"]
    if "intent" in row:
        return _trade_lines(row)
    if label.startswith("ex_div_"):
        key, name = label.removeprefix("ex_"), label.removeprefix("ex_div_")
        return [f"Право на дивиденд {name} по {state['qty'][name]} акциям, {_usd(state['due'][key])} к получению"]
    if label.startswith("pay_"):
        key = label.removeprefix("pay_")
        feed.require(
            key in previous_due and key in state["paid"] and key not in state["due"],
            "Подтверждение платежа в журнале",
        )
        amount = _usd(previous_due[key])
        if key.startswith("sale_"):
            when = "после пакета покупок" if bought_in_month else "до пакета покупок"
            return [f"Зачислена выручка за {key.removeprefix('sale_')} {when}, {amount}"]
        return [f"Зачислен дивиденд {key.removeprefix('div_')}, {amount}"]
    label_text = {"start": "Исходное состояние", "mark": "Переоценка I и M", "close": "Закрытие месяца"}
    feed.require(label in label_text, "Событие журнала")
    return [label_text[label]]


def _state_lines(row):
    state, value = row["state"], row["nav"]
    feed.require(type(value) is int and value > 0, "NAV для вывода долей")
    holdings = _stock_values(state["qty"], row["prices"])
    stock = Fraction(sum(holdings.values()), value)
    largest = Fraction(max(holdings.values(), default=0), value)
    lines = [
        f"  Касса {_usd(state['cash'])} | К получению {_usd(sum(state['due'].values()))}",
        f"  Комиссии с начала {_usd(state['fees'])} | NAV {_usd(value)}",
        f"  Доля акций {_percent(stock)} | крупнейшая доля {_percent(largest)}"
        f" | ES95 худшей смеси {_percent(row['risk']['ROBUST'])}",
    ]
    if row["label"] == "close":
        positions = ", ".join(f"{name} {state['qty'][name]}" for name in feed.NAMES if state["qty"][name])
        lines.append(f"  Акции на закрытии | {positions or '0'}")
        claims = [_claim(key, amount) for key, amount in sorted(state["due"].items())]
        lines.extend(f"  К получению | {claim}" for claim in claims)
    warnings = {"stock": "доля акций выше 80%", "issue": "доля выпуска выше 10%", "tail": "ES95 выше 5%"}
    active = [message for key, message in warnings.items() if row["flags"][key]]
    if active:
        lines.append("  Предупреждение | " + ", ".join(active))
    return lines


def _claim(key, amount):
    if key.startswith("sale_"):
        return f"выручка за {key.removeprefix('sale_')} {_usd(amount)}"
    return f"дивиденд {key.removeprefix('div_')} {_usd(amount)}"


def render(trail):
    """Представить журнал одной истории для терминала"""
    lines = ["Учебный счет R175"]
    last_month, previous_due, bought_in_month = None, {}, False
    try:
        for row in trail:
            month = row["month"]
            feed.require(
                type(month) is int and month in (0, 1, 2, 3)
                and (last_month is None or month >= last_month),
                "Месяц журнала",
            )
            if month != last_month:
                lines.extend(("", "Старт" if month == 0 else f"Месяц {month}"))
                last_month, bought_in_month = month, False
            lines.extend(_event_lines(row, previous_due, bought_in_month))
            lines.extend(_state_lines(row))
            previous_due = row["state"]["due"]
            if "intent" in row and row["intent"]["qty"] > 0:
                bought_in_month = True
    except (AttributeError, KeyError, TypeError) as error:
        raise ValueError("Структура журнала") from error
    feed.require(last_month is not None, "Журнал без состояния")
    return "\n".join(lines)


def _project(k, early, bp):
    """Закрытая сверка стоимости через переоценку и расходы из PLAN"""
    start = feed.initial()
    open_marks, first_marks, last_marks = (feed.marks(stage) for stage in (0, 1, 3))
    capital = start["cash"] + sum(start["qty"][name] * cents * feed.CENT for name, cents in open_marks.items())
    first_sales = sum(start["qty"][name] * first_marks[name] * feed.CENT for name in "ABC")
    first_buy_price = first_marks["I"] * feed.CENT
    first_buy_cost = k * first_buy_price
    cash = start["cash"] - first_buy_cost - first_buy_cost // 1_000
    if early:
        cash += first_sales - first_sales // 1_000
    second_base = first_marks["M"] * feed.CENT
    markup = bp * feed.CENT
    ask = second_base + markup
    jkl = 3 * 80
    m = min(79, max(0, cash // (ask + ask // 1_000) - jkl))

    last_sale = min(50, m) * last_marks["M"] * feed.CENT
    turnover = first_sales + first_buy_cost + (jkl + m) * ask + last_sale
    fees = turnover // 1_000
    div_i_cents = next(
        item["cents"] for _, item in feed.events(k, early, bp) if item.get("id") == "div_I" and item["kind"] == "ex"
    )
    change_i = k * (last_marks["I"] + div_i_cents - first_marks["I"]) * feed.CENT
    change_m = m * (last_marks["M"] * feed.CENT - second_base)
    final = capital + change_i + change_m - (jkl + m) * markup - fees
    return fees, final


def study():
    fees, final_nav = zip(*(_project(k, early, bp) for k, early, bp in feed.PRIMARY), strict=True)
    return {"fees": list(fees), "final_nav": list(final_nav)}
