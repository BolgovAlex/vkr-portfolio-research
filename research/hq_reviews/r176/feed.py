"""Общий календарь R176. Передача состояния и подтверждения разделены"""

from copy import deepcopy
from fractions import Fraction

from r175 import feed as old
from r175.feed import BPS, CENT, PRIMARY, UNIT, cases, require
from r175.results.astra.api import measure
from r175.results.sol_1.api import submit
from r175.results.sol_2.api import book, nav
from r175.results.sol_3.api import post
from r175.results.sol_4.api import execute

FORMAT = "R176/1"


def first(k):
    """Первое закрытие. До него у всех вариантов одинаковый календарь"""
    state, prices = old.initial(), old.marks(0)
    # Не запрашиваем следующий месяц, включая параметры зачисления и наценки
    for month, event in old.events(k, False, 0):
        require(month == 1, "Месяц")
        if event["kind"] == "close":
            break
        if event["kind"] == "ex":
            state = post(state, event)
            prices[event["name"]] -= event["cents"]
        else:
            require(event["kind"] == "trade", "Событие")
            order = event["order"]
            state = book(state, execute(order, submit(state, order), event["quote"]))
    require(prices == old.marks(1), "Отметки первого закрытия")
    return dict(format=FORMAT, month=1, state=state, prices=prices)


def buys(bp):
    require(type(bp) is int and bp in BPS, "Наценка")
    return [old.order(name, 79 if name == "M" else 80, 10000 + bp) for name in "JKLM"]


def report(order, qty):
    """Единственное окончательное подтверждение по цене лимита"""
    return dict(id=order["id"], name=order["name"], price=order["limit"], qty=qty)


def before_m(k, early, bp):
    """Учебная фикстура только для разработки ролей, после J-L по прежней подаче"""
    state = old.before_buys(k, early)
    a, b, c, m = buys(bp)
    for order in (a, b, c):
        size = submit(state, order)
        require(size == 80, "Состав фикстуры")
        state = book(state, execute(order, size, dict(price=order["limit"], size=size)))
    return state, old.marks(1), m


def limits(state, prices):
    """Предупреждения на текущей отметке, отдельно от решения о подаче"""
    value = nav(state, prices)
    equity = [prices[n] * CENT * q for n, q in state["qty"].items() if q]
    risk = measure(state, prices, old.laws())["ROBUST"]
    return dict(
        nav=value,
        es=str(risk),
        tail=risk > Fraction(1, 20),
        stock=5 * sum(equity) > 4 * value,
        issue=10 * max(equity, default=0) > value,
    )


def resume(snapshot, early, bp, strict, *, cap, plan, settle, confirm, reported_m=None):
    """На вход поступает проверенный снимок первого закрытия"""
    require(type(early) is bool and type(strict) is bool, "Режим")
    state, prices = deepcopy(snapshot["state"]), snapshot["prices"].copy()
    require(
        snapshot["month"] == 1
        and snapshot["format"] == FORMAT
        and prices == old.marks(1),
        "Формат закрытия",
    )
    start = nav(state, prices)
    state = settle(state, "before", early)
    require(nav(state, prices) == start, "Расчеты перед J")
    seen = []
    buys_log = []
    for order in buys(bp):
        before = deepcopy(state)
        if strict:
            ceiling = cap(deepcopy(state), prices.copy(), order.copy())
            decision = plan(deepcopy(state), prices.copy(), order.copy(), ceiling)
            size = decision["size"]
        else:
            size = submit(deepcopy(state), order.copy())
            decision = dict(size=size)
        require(type(size) is int and 0 <= size <= order["qty"], "Подача")
        qty = reported_m if order["name"] == "M" and reported_m is not None else size
        state, seen = confirm(state, order.copy(), size, report(order, qty), seen)
        flags = limits(state, prices)
        if strict:
            require(
                not (flags["tail"] or flags["stock"] or flags["issue"]),
                "Превышение после покупки",
            )
        buys_log.append(
            dict(
                before=before,
                order=order,
                decision=decision,
                filled=qty,
                after=deepcopy(state),
                limits=flags,
            )
        )
    before_post = nav(state, prices)
    state = settle(state, "after", early)
    prices = old.marks(2)
    require(nav(state, prices) == before_post, "Выплаты и возникновение требования")
    second = dict(
        state=deepcopy(state), prices=prices.copy(), limits=limits(state, prices)
    )
    state = settle(state, "third", early)
    require(nav(state, prices) == before_post, "Погашение права I")
    prices = old.marks(3)
    repriced = limits(state, prices)
    sale = old.order("M", -50, prices["M"])
    size = submit(state, sale)
    state = book(state, execute(sale, size, dict(price=prices["M"], size=50)))
    return dict(
        buys=buys_log,
        second=second,
        repriced=repriced,
        sold=-size,
        third=dict(state=state, prices=prices, limits=limits(state, prices)),
    )
