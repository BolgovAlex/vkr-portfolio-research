"""Проверка и подтверждение целого пакета J-M в R177"""

from copy import deepcopy
from itertools import product

from r177 import feed


def _check_limits(state, prices):
    flags = feed.prev.limits(state, prices)
    feed.require(not (flags["stock"] or flags["issue"] or flags["tail"]), "Лимиты пакета")


def transact(state, prices, bp, qty, mode):
    """Проверить полную подачу и провести только окончательные подтверждения"""
    feed.grouped(qty)
    feed.require(mode in feed.MODES, "Режим подтверждения")
    feed.require(type(bp) is int and bp in (0, 100), "Наценка R177")
    feed.require(
        isinstance(prices, dict) and prices == feed.prev.old.marks(1)
        and all(type(price) is int for price in prices.values()),
        "Отметки первого закрытия",
    )
    orders = [
        (idx, dict(intent, qty=size))
        for idx, (intent, size) in enumerate(zip(feed.prev.buys(bp), qty, strict=True))
        if size
    ]

    # Полная подача проверяется по кассе и долям до любого подтверждения
    projected = state
    for _, order in orders:
        size = order["qty"]
        quote = {"price": order["limit"], "size": size}
        projected = feed.prev.book(projected, feed.prev.execute(order, size, quote))
    _check_limits(projected, prices)

    current = deepcopy(state)
    filled = list(qty)
    rows, seen = [], []
    for idx, order in orders:
        size = order["qty"]
        ceiling = feed.cap(current, prices, order)
        decision = feed.plan(current, prices, order, ceiling)
        feed.require(decision["size"] == size, "Исходная подача")
        amount = size
        if not rows:
            if mode == "half":
                amount = size // 2
            elif mode == "reject":
                amount = 0

        before_fee = current["fees"]
        current, seen = feed.confirm(current, order, size, feed.prev.report(order, amount), seen)
        _check_limits(current, prices)
        filled[idx] = amount
        fee = current["fees"] - before_fee
        rows.append(dict(name=order["name"], submitted=size, filled=amount, fee=fee))

    return dict(state=current, filled=tuple(filled), rows=rows)


def study():
    """Сопоставить режимы у исходного контроля и его парного разбиения"""
    result = {}
    releases = []
    for k, early, bp in product((40, 80), (True, False), (0, 100)):
        state, prices = feed.opening(feed.prev.first(k), early)
        ctx = feed.context(state, prices, bp, feed.PRIMARY[3])
        control = feed.control(ctx)
        balanced = feed.split(ctx, feed.grouped(control))
        for index, qty in enumerate((control, balanced)):
            executions = [transact(state, prices, bp, qty, mode) for mode in feed.MODES]
            debit = [state["cash"] - item["state"]["cash"] for item in executions]
            releases.append(debit[0] - debit[1])
            if (k, early, bp) == feed.PRIMARY[:3] and index == 0:
                result.update(
                    primary_filled=[item["filled"] for item in executions],
                    primary_debit=debit,
                    primary_fee=[item["state"]["fees"] - state["fees"] for item in executions],
                )

    return dict(result, min_release=min(releases), max_release=max(releases))
