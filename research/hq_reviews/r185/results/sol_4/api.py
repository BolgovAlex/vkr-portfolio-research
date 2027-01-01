"""Денежное разложение разрыва с целями после закрытия TEST"""

from fractions import Fraction

from r185 import feed


_COMPONENTS = ("fees", "slippage", "cash_effect", "gate_effect", "fill_effect")


def _object(value):
    feed.require(value is not None, "нет раздела отчета", "UNKNOWN")
    feed.require(type(value) is dict, "формат раздела отчета")
    return value


def _fields(value, *keys):
    obj = _object(value)
    feed.require(set(keys) <= obj.keys(), "неполный раздел отчета", "UNKNOWN")
    return tuple(obj[k] for k in keys)


def _signed(value):
    feed.require(value is not None, "нет числа", "UNKNOWN")
    feed.require(type(value) is int, "подписанное целое")
    return value


def _orders(doc, side):
    orders = {}
    for key, fields in _object(doc).items():
        feed.require(fields is not None, "нет заявки", "UNKNOWN")
        feed.require(type(fields) is list and len(fields) == 2, "формат заявки")
        qty, limit = _signed(fields[0]), feed.integer(fields[1], 1)
        feed.require(side * qty > 0, "сторона заявки")
        orders[key] = qty, limit
    return orders


def _checked_fills(doc, orders):
    _object(doc)
    feed.require(doc.keys() <= orders.keys(), "исполнение без заявки")
    feed.require(orders.keys() <= doc.keys(), "нет подтверждения заявки", "UNKNOWN")
    for key, (ordered, limit) in orders.items():
        row = doc[key]
        feed.exact(row, ("qty", "price", "fee", "net"))
        qty = _signed(row["qty"])
        fee, net = feed.integer(row["fee"]), _signed(row["net"])
        price = row["price"]
        feed.require(qty * ordered >= 0 and abs(qty) <= abs(ordered), "количество исполнения")
        if qty:
            price = feed.integer(price, 1)
            feed.require(qty * (price - limit) <= 0, "цена вне лимита")
            feed.require(
                fee == feed.source.FEE_BP * abs(qty) * price
                and net == -qty * price * feed.CENT - fee,
                "сумма исполнения",
            )
        else:
            feed.require(price is None and fee == net == 0, "нулевой ответ")
    return doc


def _bps(value, base):
    return str(Fraction(value * 10_000, base)) if base else None


def _row(old, target, proposed, sent, fill, mark, closing, opening_nav):
    qty, price, fee = fill["qty"], fill["price"], fill["fee"]
    movement = (closing - mark) * feed.CENT
    slippage = qty * (price - mark) * feed.CENT if qty else 0
    components = dict(
        fees=fee, slippage=slippage, cash_effect=(target - old - proposed) * movement,
        gate_effect=(proposed - sent) * movement, fill_effect=(sent - qty) * movement,
    )
    gap = sum(components.values())
    turnover = abs(qty) * mark * feed.CENT
    return dict(
        old=old, target=target, proposed=proposed, sent=sent, filled=qty, held=old + qty,
        mark=mark, closing=closing, price=price, **components, gap=gap,
        filled_mark_turnover=turnover, slippage_bp=_bps(slippage, turnover),
        slippage_nav_bp=_bps(slippage, opening_nav),
        **{k + "_bp": _bps(v, opening_nav) for k, v in components.items() if k != "slippage"},
        gap_bp=_bps(gap, opening_nav),
    )


def cost(s):
    """Вернуть разрыв с заданными целями только после закрытия"""
    _object(s)
    if feed.stage(s) != "close":
        return None

    book, model, choices, sales_doc, buys_doc, close = _fields(
        s, "book", "model", "choices", "sales", "buys", "close",
    )
    feed.require(model in feed.MODELS, "метод")
    _fields(choices, model)
    target, ticket = _fields(feed.choice(s), "target", "ticket")
    target = {key: feed.integer(qty) for key, qty in _object(target).items()}
    sale_orders, buy_orders = _fields(ticket, "sells", "buys")
    preliminary_sells, preliminary_buys = _orders(sale_orders, -1), _orders(buy_orders, 1)
    sales, guard = _fields(sales_doc, "sales", "guard")
    sent_buys = _orders(_fields(guard, "buys")[0], 1)
    feed.require(
        all(k in preliminary_buys and qty <= preliminary_buys[k][0] and limit == preliminary_buys[k][1]
            for k, (qty, limit) in sent_buys.items()),
        "допуск меняет исходную заявку",
    )
    feed.require(not (preliminary_sells.keys() & preliminary_buys.keys()), "две стороны одного выпуска")
    initial = feed.snapshot(book)
    final, payments = _fields(close, "result", "payments")
    new_book, nav, fees, slippage, repricing, audit_residual = _fields(
        final, "book", "nav", "fees", "slippage", "repricing", "residual",
    )
    end = feed.snapshot(new_book)
    earned = feed.integer(_fields(payments, "earned")[0])
    feed.require(end["step"] == initial["step"] + 1, "граница закрытия")

    names = initial["old"].keys() | target.keys()
    preliminary = preliminary_sells | preliminary_buys
    sent = preliminary_sells | sent_buys
    feed.require(preliminary.keys() <= names and end["old"].keys() <= names, "лишняя позиция")
    feed.require(
        names <= initial["marks"].keys() and names <= end["marks"].keys(), "нет оценки выпуска", "UNKNOWN",
    )
    (buys,) = _fields(buys_doc, "buys")
    confirmed = _checked_fills(sales, preliminary_sells) | _checked_fills(buys, sent_buys)

    rows = {}
    no_order = (0, None)
    no_fill = dict(qty=0, price=None, fee=0)
    for key in sorted(names):
        old, desired = initial["old"].get(key, 0), target.get(key, 0)
        proposed, _ = preliminary.get(key, no_order)
        approved, _ = sent.get(key, no_order)
        change = desired - old
        feed.require(proposed == change if change <= 0 else 0 <= proposed <= change, "цель и заявка")
        row = _row(
            old, desired, proposed, approved, confirmed.get(key, no_fill),
            initial["marks"][key], end["marks"][key], initial["nav"],
        )
        feed.require(row["held"] == end["old"].get(key, 0) >= 0, "заключительный остаток")
        rows[key] = row

    totals = {k: sum(row[k] for row in rows.values()) for k in _COMPONENTS}
    turnover = sum(row["filled_mark_turnover"] for row in rows.values())
    movements = {k: (row["closing"] - row["mark"]) * feed.CENT for k, row in rows.items()}
    revaluation = sum(row["held"] * movements[k] for k, row in rows.items())
    benchmark = initial["nav"] + earned + sum(row["target"] * movements[k] for k, row in rows.items())
    gap = benchmark - end["nav"]
    residual = gap - sum(totals.values())
    feed.require(
        tuple(_signed(v) for v in (nav, fees, slippage, repricing, audit_residual))
        == (end["nav"], totals["fees"], totals["slippage"], revaluation, 0)
        and residual == 0,
        "денежное тождество закрытия",
    )
    missed = sum(totals[k] for k in ("cash_effect", "gate_effect", "fill_effect"))
    return dict(
        benchmark_nav=benchmark, actual_nav=end["nav"], gap=gap, **totals,
        start_nav=initial["nav"], filled_mark_turnover=turnover, missed_movement=missed,
        gap_bp=_bps(gap, initial["nav"]), slippage_bp=_bps(totals["slippage"], turnover),
        slippage_nav_bp=_bps(totals["slippage"], initial["nav"]),
        **{k + "_bp": _bps(v, initial["nav"]) for k, v in totals.items() if k != "slippage"},
        missed_movement_bp=_bps(missed, initial["nav"]), residual=residual, rows=rows,
    )


def _case(model, mode):
    state = feed.closed(model, mode)
    result = cost(state)
    rows = result["rows"]
    largest = min(rows, key=lambda k: (-abs(rows[k]["gap"]), k)) if rows else None
    shortfall = []
    retained = []
    for key, row in rows.items():
        movement = row["cash_effect"] + row["gate_effect"] + row["fill_effect"]
        if movement < 0 and row["target"] > row["held"]:
            shortfall.append(key)
        elif movement < 0 and row["target"] < row["held"]:
            retained.append(key)
    return dict(
        model=model, mode=mode, result=result, gate_status=state["sales"]["guard"]["status"],
        above_benchmark=result["gap"] < 0,
        favorable_short_of_target=shortfall, favorable_retained_positions=retained,
        largest_gap_row=(
            dict(security=largest, gap=rows[largest]["gap"], gap_bp=rows[largest]["gap_bp"])
            if largest is not None and rows[largest]["gap"] != 0 else None
        ),
    )


def study():
    """Сравнить закрытые варианты с полной ветвью каждого метода"""
    cases = [_case(m, mode) for m in feed.MODELS for mode in feed.MODES]
    full = {c["model"]: c["result"] for c in cases if c["mode"] == "full"}
    comparison = []
    for c in cases:
        if c["mode"] == "full":
            continue
        result, base = c["result"], full[c["model"]]
        comparison.append(dict(
            model=c["model"], mode=c["mode"],
            deltas={k: result[k] - base[k] for k in ("gap", *_COMPONENTS)},
            gate_by_security={
                k: r["gate_effect"] - base["rows"][k]["gate_effect"]
                for k, r in result["rows"].items() if r["gate_effect"] != base["rows"][k]["gate_effect"]
            },
        ))
    return dict(cases=cases, comparison_to_full=comparison)
