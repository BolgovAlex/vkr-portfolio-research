"""Лимиты по подтвержденным состояниям учебного счета R185"""

from r184.feed import FEE_BP, ISSUE
from r185 import feed


STAGES = ("signal", "sales", "buys", "close")


def _need(obj, key):
    feed.require(obj is not None, "нет состояния", "UNKNOWN")
    feed.require(type(obj) is dict, "формат состояния")
    value = obj.get(key)
    feed.require(value is not None, "нет обязательного поля " + key, "UNKNOWN")
    return value


def _signed(value):
    feed.require(value is not None, "нет целого числа", "UNKNOWN")
    feed.require(type(value) is int, "подписанное целое число")
    return value


def _rounded_margin(value):
    cent_x10 = 10 * feed.CENT
    cents = (abs(value) + cent_x10 // 2) // cent_x10
    return (-cents if value < 0 else cents) * feed.CENT


def _margins_with_cash(margin10, margin80, cash):
    return {"margin10_x10": margin10 + cash, "margin80_x10": margin80 + 8 * cash}


def _at(holdings, marks, nav):
    feed.integer(nav, 1)
    values = {key: qty * marks[key] * feed.CENT for key, qty in holdings.items()}
    equity, largest = sum(values.values()), max(values.values(), default=0)
    margin10, margin80 = nav - 10 * largest, 8 * nav - 10 * equity
    rounded10, rounded80 = _rounded_margin(margin10), _rounded_margin(margin80)
    cents = max(0, -(margin10 // feed.CENT), -(margin80 // (8 * feed.CENT)))
    cash = cents * feed.CENT
    return {
        "nav": nav,
        "equity": equity,
        "largest": sorted(key for key, value in values.items() if value == largest),
        "margin10_x10": margin10,
        "margin80_x10": margin80,
        "breach10": sorted(key for key, value in values.items() if 10 * value > nav),
        "breach80": margin80 < 0,
        "cash_to_limits": cash,
        "rounded_margin10": rounded10,
        "rounded_margin80": rounded80,
        "rounding_masks": [
            label
            for label, exact, rounded in (("10", margin10, rounded10), ("80", margin80, rounded80))
            if exact < 0 and rounded == 0
        ],
        "cash_check": {
            "at": _margins_with_cash(margin10, margin80, cash),
            "previous": _margins_with_cash(margin10, margin80, cash - feed.CENT) if cash else None,
        },
    }


def _apply(holdings, marks, orders, fills, side):
    """Учесть только сохраненные исполнения и сверить их с поданной стороной"""
    feed.require(type(orders) is dict, "формат заявок")
    feed.exact(fills, orders)
    result = holdings.copy()
    net = fees = slippage = 0
    for key, order in orders.items():
        feed.require(key is not None, "нет ключа выпуска", "UNKNOWN")
        feed.require(isinstance(key, str) and ISSUE.fullmatch(key), "ключ TEST")
        feed.require(key in marks, "нет сигнальной отметки", "UNKNOWN")
        feed.require(order is not None, "нет строки заявки", "UNKNOWN")
        feed.require(type(order) is list and len(order) == 2, "формат строки заявки")
        sent, limit = _signed(order[0]), feed.integer(order[1], 1)
        feed.require(side * sent > 0, "сторона заявки")
        trade = fills[key]
        feed.exact(trade, ("qty", "price", "fee", "net"))
        qty = _signed(trade["qty"])
        fee, flow = feed.integer(trade["fee"]), _signed(trade["net"])
        feed.require(0 <= side * qty <= side * sent, "количество вне заявки")
        if qty == 0:
            feed.require(trade["price"] is None and fee == flow == 0, "поток при отказе")
            continue
        price = feed.integer(trade["price"], 1)
        feed.require(side * (price - limit) <= 0, "цена вне лимита")
        feed.require(
            fee == abs(qty) * price * FEE_BP and flow == -qty * price * feed.CENT - fee,
            "сумма исполнения",
        )
        current = result.get(key, 0) + qty
        feed.require(current >= 0, "отрицательный остаток")
        if current:
            result[key] = current
        else:
            del result[key]
        net += flow
        fees += fee
        slippage += qty * (price - marks[key]) * feed.CENT
    return result, net, fees, slippage


def limits(s):
    ctx = feed.snapshot(_need(s, "book"))
    stage = feed.stage(s)
    marks, held, nav = ctx["marks"], ctx["old"], ctx["nav"]
    reports = dict.fromkeys(STAGES)
    reports["signal"] = _at(held, marks, nav)
    if stage == "plan":
        return reports

    model = _need(s, "model")
    feed.require(model in feed.MODELS, "метод")
    choice = _need(_need(s, "choices"), model)
    ticket = _need(choice, "ticket")
    sales = _need(s, "sales")
    guard = _need(sales, "guard")
    feed.require(type(guard) is dict, "формат допуска")
    held, sale_net, fees, slip = _apply(
        held, marks, _need(ticket, "sells"), _need(sales, "sales"), -1
    )
    nav -= fees + slip
    if "nav_sales" in guard:
        feed.require(nav == feed.integer(guard["nav_sales"], 1), "капитал после продаж")
    reports["sales"] = {**_at(held, marks, nav), "fees": fees, "slippage": slip}
    if stage == "sales":
        return reports

    buys = _need(_need(s, "buys"), "buys")
    held, buy_net, fees, slip = _apply(held, marks, _need(guard, "buys"), buys, 1)
    cash = feed.integer(ctx["cash"] + buy_net)
    nav -= fees + slip
    reports["buys"] = {**_at(held, marks, nav), "fees": fees, "slippage": slip}
    if stage == "buys":
        return reports

    close = _need(s, "close")
    payments, result = _need(close, "payments"), _need(close, "result")
    end = feed.snapshot(_need(result, "book"))
    feed.require(end["step"] == ctx["step"] + 1 and end["old"] == held, "шаг или состав закрытия")
    feed.require(end["nav"] == feed.integer(_need(result, "nav"), 1), "капитал закрытия")
    earned, credited = (feed.integer(_need(payments, key)) for key in ("earned", "credited"))
    feed.require(
        end["cash"] == cash + credited
        and end["claims"] == _need(payments, "claims")
        and sum(end["claims"].values()) == sum(ctx["claims"].values()) + sale_net + earned - credited,
        "баланс денег и требований",
    )
    before_price = _at(held, marks, nav + earned)
    end_report = _at(held, end["marks"], end["nav"])
    repricing = end_report["equity"] - before_price["equity"]
    feed.require(
        end["nav"] - before_price["nav"] == repricing == _signed(_need(result, "repricing")),
        "баланс переоценки",
    )
    checks = {"breach10": bool(end_report["breach10"]), "breach80": end_report["breach80"]}
    for key, expected in checks.items():
        feed.require(_need(result, key) is expected, "признак превышения на закрытии")
    reports["close"] = {
        **end_report,
        "earned": earned,
        "repricing": repricing,
        "before_repricing": before_price,
    }
    return reports


def _timeline(report):
    stages = [(k, report[k]) for k in STAGES[:-1]]
    stages.extend(
        (("before_repricing", report["close"]["before_repricing"]), ("close", report["close"]))
    )
    previous_names, previous80 = set(), False
    first = None
    cleared, recurring, changes = [], [], []
    for name, row in stages:
        names, breached80 = set(row["breach10"]), row["breach80"]
        active = bool(names) or breached80
        prior = bool(previous_names) or previous80
        if active and not prior:
            if first is None:
                first = name
            else:
                recurring.append(name)
        if prior and not active:
            cleared.append(name)
        if names != previous_names or breached80 != previous80:
            changes.append(
                {
                    "stage": name,
                    "new10": sorted(names - previous_names),
                    "resolved10": sorted(previous_names - names),
                    "breach80": breached80,
                }
            )
        previous_names, previous80 = names, breached80
    return {"first_breach": first, "cleared": cleared, "recurring": recurring, "changes": changes}


def study():
    cases = []
    for model in feed.MODELS:
        for mode in feed.MODES:
            report = limits(feed.closed(model, mode))
            cases.append(
                {"model": model, "mode": mode, "limits": report, "timeline": _timeline(report)}
            )
    return {"cases": cases}
