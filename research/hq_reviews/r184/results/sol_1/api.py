"""Учебные цели Марковица и допуск префикса покупок R184"""

from r105.results.sol_1 import markowitz
from r184 import feed


BUY_PER_CENT = feed.CENT + feed.FEE_BP


def _issue(key):
    feed.require(key is not None, "нет ключа выпуска", "UNKNOWN")
    feed.require(isinstance(key, str) and feed.ISSUE.fullmatch(key), "ключ TEST")


def _check_context(ctx):
    feed.exact(ctx, ("step", "cash", "old", "claims", "marks", "nav"))
    marks = ctx["marks"]
    feed.require(marks is not None, "нет отметок", "UNKNOWN")
    feed.require(type(marks) is dict, "формат отметок")
    for key, mark in marks.items():
        _issue(key)
        feed.integer(mark, 1)
    nav = feed.check_state(ctx["step"], ctx["cash"], ctx["old"], ctx["claims"], marks)
    feed.require(nav == feed.integer(ctx["nav"], 1), "сумма входного счета")


def target(ctx, selected):
    _check_context(ctx)
    feed.require(selected is not None, "нет выбранной восьмерки", "UNKNOWN")
    feed.require(type(selected) in (list, tuple), "формат выбранной восьмерки")
    for key in selected:
        _issue(key)
    return markowitz.target(ctx["nav"], ctx["old"], ctx["marks"], tuple(selected))


def _qty(value):
    feed.require(value is not None, "нет количества", "UNKNOWN")
    feed.require(type(value) is int, "количество должно быть целым")
    return value


def _check_orders(ctx, side, buying):
    feed.require(side is not None, "нет стороны пакета", "UNKNOWN")
    feed.require(type(side) is dict, "формат стороны пакета")
    for key, order in side.items():
        _issue(key)
        feed.require(key in ctx["marks"], "нет отметки заявки", "UNKNOWN")
        feed.require(order is not None, "нет параметров заявки", "UNKNOWN")
        feed.require(type(order) in (list, tuple) and len(order) == 2, "формат заявки")
        qty, limit = _qty(order[0]), feed.integer(order[1], 1)
        if buying:
            feed.require(qty > 0 and limit >= ctx["marks"][key], "параметры покупки")
        else:
            feed.require(-ctx["old"].get(key, 0) <= qty < 0, "продажа сверх остатка")


def _reserve(buys):
    return sum(qty * limit * BUY_PER_CENT for qty, limit in buys.values())


def _after_sales(ctx, orders, sales):
    feed.exact(sales, orders)
    marks = ctx["marks"]
    values = {key: qty * marks[key] * feed.CENT for key, qty in ctx["old"].items()}
    nav = ctx["nav"]
    for key, (ordered, limit) in orders.items():
        fill = sales[key]
        feed.exact(fill, ("qty", "price", "fee", "net"))
        qty = _qty(fill["qty"])
        feed.require(ordered <= qty <= 0, "исполнение продажи вне заявки")
        fee, net = feed.integer(fill["fee"]), feed.integer(fill["net"])
        if not qty:
            feed.require(fill["price"] is None and fee == net == 0, "ненулевой поток при отказе")
            continue
        price = feed.integer(fill["price"], 1)
        feed.require(price >= limit, "цена продажи ниже лимита")
        feed.require(
            fee == -qty * price * feed.FEE_BP and net == -qty * price * feed.CENT - fee,
            "баланс продажи",
        )
        delta = qty * marks[key] * feed.CENT
        values[key] += delta
        nav += delta + net
    return feed.integer(nav, 1), values


def _margins(nav, equity, largest):
    return 8 * nav - 10 * equity, nav - 10 * largest


def _result(status, buys, reserve, nav_sales, nav_floor, equity, largest):
    margin80, margin10 = _margins(nav_floor, equity, largest)
    return {
        "status": status,
        "buys": buys,
        "reserve": reserve,
        "nav_sales": nav_sales,
        "nav_floor": nav_floor,
        "margin80_x10": margin80,
        "margin10_x10": margin10,
    }


def guard(ctx, ticket, sales):
    _check_context(ctx)
    feed.exact(ticket, ("sells", "buys", "reserve"))
    _check_orders(ctx, ticket["sells"], buying=False)
    _check_orders(ctx, ticket["buys"], buying=True)
    feed.require(feed.integer(ticket["reserve"]) == _reserve(ticket["buys"]), "резерв пакета")
    nav_sales, values = _after_sales(ctx, ticket["sells"], sales)
    equity, largest = sum(values.values()), max(values.values(), default=0)
    if min(_margins(nav_sales, equity, largest)) < 0:
        return _result("BREACH", {}, 0, nav_sales, nav_sales, equity, largest)

    nav = nav_sales
    reserve = 0
    buys = {}
    status = "FULL"
    for key in sorted(ticket["buys"]):
        requested, limit = ticket["buys"][key]
        unit_cost = BUY_PER_CENT * limit
        marked = ctx["marks"][key] * feed.CENT
        loss = unit_cost - marked
        current_value = values.get(key, 0)
        margin80, margin10 = _margins(nav, equity, largest)
        count = min(
            requested,
            (ctx["cash"] - reserve) // unit_cost,
            margin80 // (8 * loss + 10 * marked),
            margin10 // loss,
            (nav - 10 * current_value) // (loss + 10 * marked),
        )
        if count:
            buys[key] = [count, limit]
            reserve += count * unit_cost
            nav -= count * loss
            equity += count * marked
            largest = max(largest, current_value + count * marked)
        if count < requested:
            status = "CUT"
            break
    return _result(status, buys, reserve, nav_sales, nav, equity, largest)


def _example_sale(qty, price=None):
    if not qty:
        return {"qty": 0, "price": None, "fee": 0, "net": 0}
    fee = -qty * price * feed.FEE_BP
    return {"qty": qty, "price": price, "fee": fee, "net": -qty * price * feed.CENT - fee}


def _example_branch(ctx, ticket, sales):
    result = guard(ctx, ticket, sales)
    return {
        "sales_qty": {key: row["qty"] for key, row in sales.items()},
        "sale_fee": sum(row["fee"] for row in sales.values()),
        "sale_net_claim": sum(row["net"] for row in sales.values()),
        "cash_slack": ctx["cash"] - result["reserve"],
        "guard": result,
    }


def study():
    book = feed.initial()
    ctx = feed.snapshot(book)
    selected = sorted(book["history"][-1]["active"])[:8]
    goal = target(ctx, selected)

    ex = feed.example()
    ticket, full = ex["ticket"], ex["sales"]
    half = {
        key: _example_sale(-((-row["qty"]) // 2), row["price"]) for key, row in full.items()
    }
    zero = {key: _example_sale(0) for key in full}
    first_sale = min(full)
    at_mark = dict(zero)
    at_mark[first_sale] = _example_sale(full[first_sale]["qty"], ctx["marks"][first_sale])

    first_buy = min(ticket["buys"])
    qty, limit = ticket["buys"][first_buy]
    later = min(key for key in ctx["marks"] if key > first_buy and key not in ticket["buys"])
    later_mark = ctx["marks"][later]
    extended_buys = {
        **ticket["buys"],
        first_buy: [qty + 1, limit],
        later: [1, later_mark + later_mark * feed.BAND_BP // feed.CENT],
    }
    extended = dict(ticket, buys=extended_buys, reserve=_reserve(extended_buys))
    branches = (("full", full), ("half", half), ("zero", zero))
    return {
        "M": {
            "selected": selected,
            "target": goal,
            "target_mark": sum(q * ctx["marks"][key] * feed.CENT for key, q in goal.items()),
        },
        "manual": {name: _example_branch(ctx, ticket, sales) for name, sales in branches},
        "fee_at_mark": _example_branch(ctx, ticket, at_mark),
        "partial_prefix": {
            "requested_buys": extended_buys,
            **_example_branch(ctx, extended, full),
        },
    }
