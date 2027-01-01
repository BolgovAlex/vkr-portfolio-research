"""Подтверждение одной заявки для учебного счета R175"""

from collections.abc import Mapping

from r175 import feed


def _commission(price, qty):
    # При ставке 10 б.п. один цент оборота дает ровно 10 миллионных USD
    return price * feed.CENT * abs(qty) // 1000


def execute(order, submitted, quote):
    """Исполнить допустимую часть заявки по цене и объему текущей котировки"""
    feed.require(isinstance(order, Mapping) and isinstance(quote, Mapping), "Формат заявки")
    order_id, name = order.get("id"), order.get("name")
    qty, limit = order.get("qty"), order.get("limit")
    price, size = quote.get("price"), quote.get("size")
    feed.require(isinstance(order_id, str) and order_id.strip() and name in feed.NAMES, "Заявка")
    feed.require(all(type(v) is int for v in (qty, submitted, limit, price, size)), "Целые поля")
    feed.require(qty != 0 and limit > 0 and price > 0 and size >= 0, "Количество или цена")
    feed.require(submitted * qty >= 0 and abs(submitted) <= abs(qty), "Размер подачи")

    if qty > 0:
        filled = min(submitted, size) if price <= limit else 0
    else:
        filled = -min(-submitted, size) if price >= limit else 0
    return dict(id=order_id, name=name, qty=filled, price=price, fee=_commission(price, filled))


def _purchase_m(k, early, bp):
    cash = feed.before_buys(k, early)["cash"]
    for month, event in feed.events(k, early, bp):
        if month != 2 or event["kind"] != "trade":
            continue
        order = event["order"]
        limit = order["limit"]
        per_share = limit * feed.CENT + _commission(limit, 1)
        submitted = min(order["qty"], cash // per_share)
        fill = execute(order, submitted, event["quote"])
        cash -= fill["qty"] * fill["price"] * feed.CENT + fill["fee"]
        if order["name"] == "M":
            return fill["qty"]
    raise ValueError("В фикстуре отсутствует покупка M")


def study():
    """Подтверждения I и эффект цены на количество M при равных условиях"""
    fills = []
    for k, early, bp in feed.PRIMARY:
        trades = (
            event for month, event in feed.events(k, early, bp)
            if month == 1 and event["kind"] == "trade" and event["order"]["name"] == "I"
        )
        event = next(trades, None)
        feed.require(event is not None, "В фикстуре отсутствует покупка I")
        order = event["order"]
        fills.append(execute(order, order["qty"], event["quote"]))

    bought = {(k, early, bp): _purchase_m(k, early, bp) for k, early, bp in feed.cases()}
    lost = {
        str(bp): sum(bought[k, early, 0] - quantity
                     for (k, early, shift), quantity in bought.items() if shift == bp)
        for bp in feed.BPS
    }
    return {
        "filled_i": [fill["qty"] for fill in fills],
        "fee_i": [fill["fee"] for fill in fills],
        "lost_m": lost,
    }
