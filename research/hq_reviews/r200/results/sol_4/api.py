"""Цена учебного исполнения на текущем этапе и сравнение завершенных пар"""

from fractions import Fraction

from r200 import feed


PHASES = ("plan", "sales", "buys", "close")
COLUMNS = [
    "Выпуск и отметка", "Исходно и лимит", "Очередь / защита, шт.", "Ответ и цена",
    "Снято / недопоставка, шт.", "Комиссия", "Уступка",
]


def _bps(value, turnover):
    return str(Fraction(value * 10_000, turnover)) if turnover else None


def _costs(fee, slippage, turnover):
    return {
        "fee": fee,
        "slippage": slippage,
        "turnover": turnover,
        "fee_bp": _bps(fee, turnover),
        "slippage_bp": _bps(slippage, turnover),
    }


def _amounts(qty, price, mark, fee):
    turnover = abs(qty) * mark * feed.CENT
    return _costs(fee, qty * (price - mark) * feed.CENT, turnover)


def _records(state, view):
    phase, model = view["phase"], view["model"]
    feed.require(phase in PHASES and model == state["model"], "этап исполнения")
    sold = phase in ("sales", "buys", "close")
    bought = phase in ("buys", "close")
    ticket = state["choices"][model]["ticket"]
    marks = state["book"]["history"][-1]["marks"]
    protection = view["protection"] if sold else None
    protected = protection["ticket"]["orders"] if protection and protection["ticket"] is not None else None
    sell_replies = state["sales"]["sales"] if sold else None
    buy_queue = state["sales"]["guard"]["buys"] if sold else None
    buy_replies = state["buys"]["buys"] if bought else None
    closed_cost = view["cost"]["rows"] if phase == "close" else None
    result = []
    for side, orders, queue, replies in (
        ("SELL", ticket["sells"], ticket["sells"], sell_replies),
        ("BUY", ticket["buys"], buy_queue, buy_replies),
    ):
        for name, (ordered, limit) in sorted(orders.items()):
            mark = marks[name]
            planned = abs(ordered)
            admitted = abs(queue.get(name, (0, None))[0]) if queue is not None else None
            offered = protected.get(name, (0, None))[0] if side == "BUY" and protected is not None else None
            removed = planned - admitted if admitted is not None else None
            reply = replies[name] if replies is not None and admitted else None
            feed.require(replies is None or not admitted or reply is not None, "нет ответа по заявке", "UNKNOWN")
            fill = abs(reply["qty"]) if reply is not None else None
            if reply is not None:
                unfilled = admitted - fill
                shortfall = [unfilled, unfilled] if side == "SELL" else [0, unfilled]
            else:
                shortfall = [0, 0] if admitted == 0 else None

            execution = None
            limit_case = None
            if fill:
                if closed_cost is not None:
                    prepared = closed_cost[name]
                    amounts = _costs(prepared["fees"], prepared["slippage"], prepared["filled_mark_turnover"])
                else:
                    amounts = _amounts(reply["qty"], reply["price"], mark, reply["fee"])
                execution = {"price": reply["price"], **amounts}
            elif reply is None and admitted != 0:
                qty = planned if admitted is None else admitted
                signed_qty = -qty if side == "SELL" else qty
                limit_case = _amounts(signed_qty, limit, mark, feed.FEE_BP * qty * limit)

            result.append({
                "name": name, "side": side, "mark": mark, "limit": limit,
                "planned": planned, "admitted": admitted, "protected_offer": offered,
                "removed_before_queue": removed, "reply_qty": fill,
                "unreceived_bounds": shortfall,
                "execution": execution, "limit_case": limit_case,
            })
    return result, protection


def _totals(records, field):
    parts = [row[field] for row in records if row[field] is not None]
    return _costs(*(sum(part[key] for part in parts) for key in ("fee", "slippage", "turnover")))


def _usd(value, signed=False):
    whole, micro = divmod(abs(value), feed.USD)
    fractional = f"{micro:06d}".rstrip("0").ljust(2, "0")
    sign = "-" if value < 0 else ("+" if signed and value > 0 else "")
    return f"{sign}{whole},{fractional} USD"


def _display_cost(cost, kind):
    bp = cost[f"{kind}_bp"]
    amount = _usd(cost[kind], signed=kind == "slippage")
    if bp is None:
        return f"{amount} / без оборота"
    rate = Fraction(bp)
    if 0 < abs(rate) < Fraction(1, 10_000):
        label = "от -0,0001 до 0" if rate < 0 else "от 0 до 0,0001"
    else:
        label = f"{rate:.4f}".rstrip("0").rstrip(".").replace(".", ",")
        if rate > 0 and kind == "slippage":
            label = "+" + label
    return f"{amount} / {label} б.п."


def _screen_row(row):
    name = row["name"]
    side = "продажа" if row["side"] == "SELL" else "покупка"
    admitted, offered = row["admitted"], row["protected_offer"]
    queue = "после продаж" if admitted is None else str(admitted)
    if offered is not None:
        queue = f"{queue} / {offered}"
    qty = row["reply_qty"]
    if row["execution"] is not None:
        price = _usd(row["execution"]["price"] * feed.CENT)
        answer = f"{qty} шт. по {price}"
    elif qty == 0:
        answer = "0 по ответу"
    else:
        answer = "вне очереди" if admitted == 0 else "ожидается"
    bounds = row["unreceived_bounds"]
    if bounds is None:
        shortage = "ожидается"
    elif bounds[0] == bounds[1]:
        shortage = str(bounds[0])
    else:
        shortage = f"от {bounds[0]} до {bounds[1]}"
    removed = row["removed_before_queue"]
    loss = f"{removed if removed is not None else 'ожидается'} / {shortage}"

    amounts = row["execution"] or row["limit_case"]
    if amounts is not None:
        prefix = "при лимите " if row["limit_case"] is not None else ""
        fee, slippage = (prefix + _display_cost(amounts, kind) for kind in ("fee", "slippage"))
    else:
        fee = slippage = "без исполнения"
    mark = _usd(row["mark"] * feed.CENT)
    limit = _usd(row["limit"] * feed.CENT)
    return [f"{name}, {side}, {mark}", f'{row["planned"]} шт. по {limit}', queue, answer, loss, fee, slippage]


def panel(state, view):
    """Показать только заявки, ответы и условные затраты доступного этапа"""
    try:
        records, protection = _records(state, view)
        phase = view["phase"]
    except (KeyError, IndexError):
        raise ValueError("UNKNOWN неполные данные заявки") from None
    except (AttributeError, TypeError):
        raise ValueError("STOP формат исполнения") from None

    actual = _totals(records, "execution") if phase != "plan" else None
    limit_case = _totals(records, "limit_case") if any(row["limit_case"] for row in records) else None
    metrics = []
    for amounts, label in ((actual, "по ответам"), (limit_case, "при лимите")):
        if amounts is not None:
            metrics.extend([
                [f"Комиссия {label}", _display_cost(amounts, "fee")],
                [f"Уступка {label}", _display_cost(amounts, "slippage")],
            ])

    summary = "Расходы по подтвержденным учебным ответам и расчет по ожидаемым заявкам"
    if phase == "plan":
        summary = "Условные расходы при полном исполнении исходных заявок по лимитам"
    elif limit_case is None:
        summary = "Расходы по подтвержденным учебным ответам"
    if not records:
        summary = "На этом этапе в плане нет заявок"

    note = "Базисные пункты считаются от номинала по сигнальным отметкам. Положительная уступка означает расход"
    if limit_case is not None:
        note += ". Для ожидаемых строк это сценарий полного исполнения по лимитам"
    if any(row["unreceived_bounds"] and row["unreceived_bounds"][0] != row["unreceived_bounds"][1]
           for row in records):
        note += ". Для покупок указан диапазон недопоставки, поскольку сохраненный ответ не фиксирует поданную очередь"
    if protection and protection["status"] == "STOP":
        note += ". Защищенная очередь недоступна"
    elif protection:
        note += ". Количество с защитой относится к предложению программы"

    return feed.validate_panel({
        "status": "PASS",
        "title": "Цена исполнения",
        "summary": summary,
        "metrics": metrics,
        "columns": COLUMNS.copy() if records else [],
        "rows": [_screen_row(row) for row in records],
        "note": note,
        "facts": {
            "phase": phase,
            "actual": actual,
            "limit_case": limit_case,
            "protection_status": protection["status"] if protection else None,
            "orders": records,
        },
    })


def _compare(full, guard):
    feed.require(
        full["benchmark_nav"] == guard["benchmark_nav"] and full["rows"].keys() == guard["rows"].keys(),
        "база сравнения",
    )
    by_name = {}
    for name, old in full["rows"].items():
        new = guard["rows"][name]
        same_setup = all(old[k] == new[k] for k in ("old", "target", "proposed", "sent", "mark", "closing"))
        same_common_fill_price = not new["filled"] or old["price"] == new["price"]
        cut = old["filled"] - new["filled"]
        same_side = old["filled"] == new["filled"] or old["filled"] >= new["filled"] >= 0
        feed.require(same_setup and same_side and same_common_fill_price, "несопоставимые исполнения")
        if cut:
            by_name[name] = {
                "qty": cut,
                "mark_turnover": old["filled_mark_turnover"] - new["filled_mark_turnover"],
                "fee_saving": old["fees"] - new["fees"],
                "slippage_saving": old["slippage"] - new["slippage"],
                "movement": old["fill_effect"] - new["fill_effect"],
            }

    effects = {
        "fee_saving": full["fees"] - guard["fees"],
        "slippage_saving": full["slippage"] - guard["slippage"],
        "movement": full["missed_movement"] - guard["missed_movement"],
    }
    delta = guard["actual_nav"] - full["actual_nav"]
    feed.require(
        delta == sum(effects.values()) and all(sum(row[k] for row in by_name.values()) == v for k, v in effects.items()),
        "разложение трех составляющих",
    )
    return {
        "status": "PASS",
        "full_nav": full["actual_nav"],
        "guard_nav": guard["actual_nav"],
        "nav_delta": delta,
        "effects": effects,
        "effect_shares": {k: str(Fraction(v, delta)) if delta else None for k, v in effects.items()},
        "effect_share_reason": None if delta else "ZERO_NAV_DELTA",
        "removed": by_name,
    }


def study():
    """Опубликовать факты 36 экранов и разложение трех закрытых пар TEST"""
    cases, closed = {}, {}
    for key, state, view in feed.cases():
        p = panel(state, view)
        cases[key] = {"status": p["status"], "facts": p["facts"]}
        if view["phase"] == "close":
            closed[key] = view["cost"]
    return {
        "cases": cases,
        "comparison": {
            model: _compare(closed[f"{model}/full/close"], closed[f"{model}/guard/close"])
            for model in feed.MODELS
        },
    }
