"""Месячный риск фактически удерживаемых акций учебного счета"""

import sys
from fractions import Fraction as Q
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r175 import feed
from r169.feed import risks


BP = 10_000
TAIL = Q(1, 20)
BUDGET = Q(1, 20)


def _values(state, prices):
    feed.require(
        isinstance(state, dict) and {"cash", "qty", "due", "paid", "fees"} <= state.keys()
        and isinstance(prices, dict),
        "Структура счета и отметок",
    )
    qty, due, paid = state["qty"], state["due"], state["paid"]
    feed.require(
        isinstance(qty, dict) and qty.keys() == set(feed.NAMES)
        and isinstance(due, dict) and isinstance(paid, list),
        "Состав счета",
    )
    feed.require(
        all(type(x) is int and x >= 0
            for x in (state["cash"], state["fees"], *qty.values(), *due.values())),
        "Суммы и количества",
    )
    try:
        credited = set(paid)
    except TypeError:
        raise ValueError("Идентификатор платежа") from None
    feed.require(len(credited) == len(paid) and credited.isdisjoint(due), "Повтор платежа")

    stock = 0
    for name, count in qty.items():
        if count:
            price = prices.get(name)
            feed.require(type(price) is int and price > 0, "Отметка позиции")
            stock += count * price * feed.CENT

    # Комиссия уже удержана из кассы или выручки по продаже
    nav = stock + state["cash"] + sum(due.values())
    feed.require(nav > 0, "Неположительная стоимость счета")
    return stock, nav


def _risk(stock, nav, laws):
    feed.require(
        isinstance(laws, tuple) and len(laws) == 2 and all(
            isinstance(law, tuple) and len(law) == 40
            and all(type(change) is int for change in law)
            for law in laws
        ),
        "Сценарии",
    )
    # Один и тот же сдвиг действует на все удерживаемые выпуски
    h, b = (tuple(Q(-change * stock, BP * nav) for change in law) for law in laws)
    return risks(h, b)[0]


def measure(state, prices, laws):
    """Пять оценок ES95 в долях текущего NAV, деньги и требования постоянны"""
    stock, nav = _values(state, prices)
    return _risk(stock, nav, laws)


def study():
    laws = feed.laws()
    unit = _risk(1, 1, laws)
    # На изломе все отрицательные изменения заполняют ровно 5% массы
    ph, pb = (Q(sum(x < 0 for x in law), len(law)) for law in laws)
    feed.require(ph < TAIL < pb, "Масса потерь")
    weight_h = (pb - TAIL) / (pb - ph)
    mh, mb = (Q(sum(-x for x in law if x < 0), BP * len(law)) for law in laws)
    factor = unit["ROBUST"]
    feed.require(
        factor == (weight_h * mh + (1 - weight_h) * mb) / TAIL
        and factor > max(unit["MAX"], unit["MIX"]),
        "Достижимость внутренней смеси",
    )
    prices = feed.marks(1)
    before = [
        str(measure(feed.before_buys(k, early), prices, laws)["ROBUST"])
        for k, early, _ in feed.PRIMARY
    ]
    return dict(factor=str(factor), weight_h=str(weight_h),
                stock_limit=str(BUDGET / factor), before=before)
