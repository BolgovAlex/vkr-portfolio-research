"""Доступный размер намерения и восстановление учебного пакета"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r175 import feed


def _unit_cost(cents):
    # При 10 б.п. один цент номинала дает 10 миллионных USD комиссии
    return cents * (feed.CENT + 10)


def submit(state, order):
    """Вернуть целое количество со знаком по доступным деньгам и акциям"""
    try:
        name, requested, limit, identifier = (order[key] for key in ("name", "qty", "limit", "id"))
        cash = state["cash"]
        held = state["qty"][name]
    except (KeyError, TypeError):
        raise ValueError("Неполное состояние или намерение") from None
    feed.require(
        name in feed.NAMES and isinstance(identifier, str) and bool(identifier.strip()),
        "Идентификатор намерения",
    )
    feed.require(
        type(requested) is int and type(limit) is int and limit > 0
        and type(cash) is int and cash >= 0 and type(held) is int and held >= 0,
        "Цена, количество или касса",
    )
    if requested <= 0:
        return max(requested, -held)
    return min(requested, cash // _unit_cost(limit))


def _trades(case, month):
    return tuple(
        event for event_month, event in feed.events(*case)
        if event_month == month and event["kind"] == "trade"
    )


def _full_limit(cash, package_cost, first_cost, maximum):
    available = cash - package_cost
    return None if available < 0 else min(maximum, available // first_cost)


def _package(bp):
    trades = _trades((0, False, bp), 2)
    orders = tuple(event["order"] for event in trades)
    feed.require(tuple(order["name"] for order in orders) == tuple("JKLM"), "Порядок покупок")
    limit = orders[-1]["limit"]
    feed.require(
        all(item["quote"]["price"] == order["limit"] == limit
            and item["quote"]["size"] >= order["qty"] > 0
            for item, order in zip(trades, orders, strict=True)),
        "Учебная цена и объем",
    )
    return orders


def _case(case, orders, first_cash, first_cost, receipt):
    k, early, _ = case
    state = feed.before_buys(k, early)
    opening = state["cash"]
    feed.require(opening == first_cash - k * first_cost + receipt * early, "Касса перед покупками")

    total = sum(order["qty"] for order in orders)
    target_m = orders[-1]["qty"]
    cost = _unit_cost(orders[-1]["limit"])
    for order in orders:
        bought = submit(state, order)
        state["cash"] -= bought * _unit_cost(order["limit"])
    expected = min(target_m, max(0, opening // cost - (total - target_m)))
    feed.require(bought == expected, "Сверка покупки M")
    return bought, max(0, total * cost - opening)


def study():
    """Проверить формулы и последовательную кассу на заданных сочетаниях"""
    first, = (event["order"] for event in _trades((0, False, 0), 1) if event["order"]["name"] == "I")
    first_cash = feed.initial()["cash"]
    first_cost = _unit_cost(first["limit"])
    receipt = feed.before_buys(0, True)["cash"] - first_cash

    packages = {bp: _package(bp) for bp in feed.BPS}
    until = {
        bp: _full_limit(
            first_cash, sum(order["qty"] * _unit_cost(order["limit"]) for order in orders),
            first_cost, first["qty"],
        )
        for bp, orders in packages.items()
    }

    results = {}
    shortened = 0
    for case in feed.cases():
        k, early, bp = case
        orders = packages[bp]
        bought, extra = _case(case, orders, first_cash, first_cost, receipt)
        full = bought == orders[-1]["qty"]
        feed.require(full == (extra == 0), "Граница восстановления пакета")
        if not early:
            feed.require(full == (until[bp] is not None and k <= until[bp]), "Граница раннего исполнения")
        shortened += not full
        results[case] = bought, extra

    return dict(
        bought_m=[results[case][0] for case in feed.PRIMARY],
        extra_cash=[results[case][1] for case in feed.PRIMARY],
        full_until={str(bp): bound for bp, bound in until.items()},
        shortened=shortened,
    )
