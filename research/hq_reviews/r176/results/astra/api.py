"""Потолок одной покупки по месячному ES95 для заданных законов R175"""

from r175.results.sol_1.api import _unit_cost
from r176 import feed


def cap(state, prices, order):
    """Наибольшее допустимое исполнение только по риску в пределах намерения"""
    feed.require(
        isinstance(order, dict) and order.keys() == {"id", "name", "qty", "limit"},
        "Поля намерения",
    )
    name, requested, limit = order["name"], order["qty"], order["limit"]
    feed.require(
        isinstance(order["id"], str) and order["id"].strip()
        and name in feed.old.NAMES
        and type(requested) is int and requested > 0
        and type(limit) is int and limit > 0,
        "Намерение покупки",
    )

    value = feed.nav(state, prices)
    feed.require(value > 0 and all(prices[n] > 0 for n, q in state["qty"].items() if q),
                 "Стоимость и отметки счета")
    price = prices.get(name)
    feed.require(type(price) is int and price > 0, "Отметка покупки")
    stock = value - state["cash"] - sum(state["due"].values())

    # ROBUST = (121/1900) S/V, бюджет 1/20 допускает 121 S <= 95 V
    room = 95 * value - 121 * stock
    feed.require(room >= 0, "Исходное нарушение бюджета ES95")
    mark = price * feed.CENT
    debit = _unit_cost(limit)
    # 121 * mark + 95 * (debit - mark) положительно и при цене ниже отметки
    return min(requested, room // (26 * mark + 95 * debit))


def _static(state, prices, order: dict) -> int:
    """Сравнение при замораживании NAV непосредственно перед подачей"""
    stock = sum(q * prices[n] * feed.CENT for n, q in state["qty"].items() if q)
    room = 95 * feed.nav(state, prices) - 121 * stock
    return min(order["qty"], room // (121 * prices[order["name"]] * feed.CENT))


def study():
    order: dict
    primary = [cap(*feed.before_m(*case)) for case in feed.PRIMARY]
    first_cut = []
    overstatement = 0
    for bp in feed.BPS:
        first = None
        for k in range(81):
            state, prices, order = feed.before_m(k, True, bp)
            actual = cap(state, prices, order)
            static = _static(state, prices, order)
            feed.require(actual <= static, "Порядок границ при наценке")
            if first is None and actual < order["qty"]:
                first = k
            overstatement = max(overstatement, static - actual)
        first_cut.append(first)
    return dict(primary_cap=primary, first_cut_k=first_cut,
                max_overstatement=overstatement)
