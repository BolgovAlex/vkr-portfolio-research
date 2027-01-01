"""Общий искусственный счет R175. Деньги в миллионных USD, цены в центах"""

from copy import deepcopy
from fractions import Fraction as Q
from itertools import product

UNIT = 1_000_000
CENT = 10_000
NAMES = tuple("ABCDEFGHIJKLM")
BPS = (0, 1, 10, 100)
PRIMARY = ((40, True, 0), (40, False, 0), (80, True, 0), (80, False, 0))


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def cases():
    return product(range(81), (True, False), BPS)


def initial():
    return dict(
        cash=35900 * UNIT,
        qty={s: 80 if s in "ABCDEFGH" else 0 for s in NAMES},
        due={},
        paid=[],
        fees=0,
    )


def marks(stage):
    require(stage in (0, 1, 2, 3), "Этап")
    p = dict.fromkeys(NAMES, 10000)
    if stage == 0:
        p["A"] = 10125
    if stage == 2:
        p["I"] = 9900
    if stage == 3:
        p.update(I=10300, M=9700)
    return p


def laws():
    return ((-900,) + (100,) * 39, (-400,) * 20 + (100,) * 20)


def order(name, qty, limit):
    return dict(
        id=("buy_" if qty > 0 else "sale_") + name, name=name, qty=qty, limit=limit
    )


def trade(name, qty, price, capacity):
    return dict(
        kind="trade",
        order=order(name, qty, price),
        quote=dict(price=price, size=capacity),
    )


def dividends(name, rate):
    return dict(kind="ex", id="div_" + name, name=name, cents=rate)


def pay(key):
    return dict(kind="pay", id=key)


def events(k, early, bp):
    require(
        type(k) is int
        and 0 <= k <= 80
        and type(early) is bool
        and type(bp) is int
        and bp in BPS,
        "Параметры",
    )
    yield 1, dividends("A", 125)
    for name in "ABC":
        yield 1, trade(name, -80, 10000, 80)
    yield 1, trade("I", 80, 10000, k)
    yield 1, dict(kind="close")
    if early:
        for name in "ABC":
            yield 2, pay("sale_" + name)
    for name in "JKLM":
        yield 2, trade(name, 79 if name == "M" else 80, 10000 + bp, 80)
    if not early:
        for name in "ABC":
            yield 2, pay("sale_" + name)
    yield 2, pay("div_A")
    yield 2, dividends("I", 100)
    yield 2, dict(kind="close")
    yield 3, pay("div_I")
    yield 3, dict(kind="mark")
    yield 3, trade("M", -50, 9700, 50)
    yield 3, dict(kind="close")


def before_buys(k, early):
    """Фикстура для изолированных модулей, в последовательный учет не поступает"""
    require(type(k) is int and 0 <= k <= 80 and type(early) is bool, "Фикстура")
    s = initial()
    s["qty"].update(A=0, B=0, C=0, I=k)
    s["cash"] -= k * 100_100_000
    s["fees"] = (240 + k) * 100_000
    s["due"]["div_A"] = 100 * UNIT
    for name in "ABC":
        key = "sale_" + name
        if early:
            s["paid"].append(key)
            s["cash"] += 7992 * UNIT
        else:
            s["due"][key] = 7992 * UNIT
    return s


def replay(k, early, bp, *, submit, execute, post, book, nav, measure):
    """Передаем модулю решения только текущий счет и одно намерение"""
    state = initial()
    prices = marks(0)
    trail = []

    def snapshot(month, label, **details):
        value = nav(deepcopy(state), prices.copy())
        risk = measure(deepcopy(state), prices.copy(), laws())
        exposure = [prices[s] * CENT * q for s, q in state["qty"].items() if q]
        require(
            value > 0 and state["cash"] >= 0 and min(state["qty"].values()) >= 0,
            "Баланс",
        )
        flags = dict(
            stock=5 * sum(exposure) > 4 * value,
            issue=10 * max(exposure, default=0) > value,
            tail=risk["ROBUST"] > Q(1, 20),
        )
        trail.append(
            dict(
                month=month,
                label=label,
                state=deepcopy(state),
                prices=prices.copy(),
                nav=value,
                risk=risk,
                flags=flags,
                **details,
            )
        )

    snapshot(0, "start")
    for month, event in events(k, early, bp):
        kind = event["kind"]
        details = {}
        label = kind
        if kind == "trade":
            action = event["order"]
            size = submit(deepcopy(state), action.copy())
            fill = execute(action.copy(), size, event["quote"].copy())
            state = book(deepcopy(state), fill.copy())
            details = dict(intent=action, submitted=size, fill=fill)
            label = action["id"]
        elif kind in ("ex", "pay"):
            before = nav(deepcopy(state), prices.copy())
            state = post(deepcopy(state), event.copy())
            if kind == "ex":
                prices[event["name"]] -= event["cents"]
            require(
                nav(deepcopy(state), prices.copy()) == before,
                "Зачисление или право меняет NAV",
            )
            label = kind + "_" + event["id"]
        elif kind == "mark":
            prices = marks(3)
        else:
            require(kind == "close" and prices == marks(month), "Закрытие")
        snapshot(month, label, **details)
    return trail
