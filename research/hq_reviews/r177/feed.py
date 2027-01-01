"""Единая финансовая область и сценарии выбора на счете R176"""

from dataclasses import dataclass
from fractions import Fraction
from itertools import product

from r160.feed import scenarios
from r176 import feed as prev
from r176.feed import CENT, UNIT, require
from r176.results.astra.api import cap
from r176.results.sol_1.api import plan
from r176.results.sol_2.api import decode, encode
from r176.results.sol_3.api import settle
from r176.results.sol_4.api import confirm

FORECASTS = {
    "near": ((0, 240, 120), (0, 200, 140)),
    "split": ((0, 240, 60), (0, 60, 240)),
    "opposite": ((0, 320, -160), (0, -160, 320)),
    "quiet": ((0, 0, 0), (0, 0, 0)),
}
PRIMARY = (80, True, 0, "near")
MODES = ("full", "half", "reject")
NAMES = "JKLM"
MAX_Q = (80, 80, 80, 79)
MARK = 100 * UNIT


@dataclass(frozen=True)
class Context:
    nav: int
    stock: int
    cash: int
    debit: int
    max_count: int
    H: tuple
    B: tuple

    @property
    def loss(self):
        return self.debit - MARK


def cases():
    return product((40, 80), (True, False), (0, 100), FORECASTS)


def opening(snapshot, early):
    """Только поступившие к решению выплаты из проверенного первого закрытия"""
    require(type(early) is bool, "Срок выручки")
    saved = decode(encode(snapshot))
    state = settle(saved["state"], "before", early)
    prices = saved["prices"]
    require(
        prev.nav(state, prices) == prev.nav(saved["state"], prices),
        "Зачисление меняет NAV",
    )
    return state, prices


def context(state, prices, bp, profile):
    """Решение не получает дату будущего платежа или будущие цены"""
    require(
        prices == prev.old.marks(1) and all(state["qty"][n] == 0 for n in NAMES),
        "Счет перед J",
    )
    require(
        type(bp) is int and bp in (0, 100) and profile in FORECASTS,
        "Наценка или прогноз",
    )
    laws = prev.old.laws()
    require(
        laws == ((-900,) + (100,) * 39, (-400,) * 20 + (100,) * 20),
        "Стрессовые законы R175",
    )
    value = prev.nav(state, prices)
    stock = sum(state["qty"][n] * p * CENT for n, p in prices.items())
    stress = prev.measure(state, prices, laws)["ROBUST"]
    require(
        stress == Fraction(121 * stock, 1900 * value) and stress <= Fraction(1, 20),
        "Общий стресс",
    )
    debit = (10000 + bp) * 10010
    loss = debit - MARK
    worst = value - 319 * loss
    largest = max(*[state["qty"][n] * p * CENT for n, p in prices.items()], 80 * MARK)
    require(
        loss >= 0 and worst > 0 and 10 * largest <= worst,
        "Лимит выпуска требует раздельного расчета",
    )
    capacity = min(
        319,
        state["cash"] // debit,
        (4 * value - 5 * stock) // (5 * MARK + 4 * loss),
        (95 * value - 121 * stock) // (121 * MARK + 95 * loss),
    )
    require(capacity >= 0, "EMPTY")
    h, b = FORECASTS[profile]
    return Context(
        value, stock, state["cash"], debit, capacity, scenarios(h), scenarios(b)
    )


def example(k, early, bp, profile):
    state, prices = opening(prev.first(k), early)
    return context(state, prices, bp, profile)


def pairs(ctx):
    """Каждая допустимая пара итогов двух групп один раз"""
    for x in range(min(160, ctx.max_count) + 1):
        for y in range(min(159, ctx.max_count - x) + 1):
            yield x, y


def valid(ctx, pair):
    return (
        type(pair) is tuple
        and len(pair) == 2
        and all(type(n) is int for n in pair)
        and 0 <= pair[0] <= 160
        and 0 <= pair[1] <= 159
        and sum(pair) <= ctx.max_count
    )


def split(ctx, pair):
    require(valid(ctx, pair), "Пара количеств")
    x, y = pair
    return ((x + 1) // 2, x // 2, (y + 1) // 2, y // 2)


def control(ctx):
    """Последовательное заполнение заявок J, K, L и M из R176"""
    left = ctx.max_count
    qty = []
    for bound in MAX_Q:
        n = min(left, bound)
        qty.append(n)
        left -= n
    return tuple(qty)


def grouped(qty):
    require(
        type(qty) is tuple
        and len(qty) == 4
        and all(
            type(x) is int and 0 <= x <= n for x, n in zip(qty, MAX_Q, strict=True)
        ),
        "Количество J-M",
    )
    return qty[0] + qty[1], qty[2] + qty[3]


def wealth(ctx, pair, model):
    """Двенадцать целых стоимостей в миллионных USD"""
    require(valid(ctx, pair) and model in ("H", "B"), "Прогноз")
    rows = ctx.H if model == "H" else ctx.B
    x, y = pair
    net = ctx.nav - (x + y) * ctx.loss
    require(ctx.stock % 10000 == 0, "Точность исходной стоимости")
    held = ctx.stock // 10000
    left = x * (MARK // 10000)
    right = y * (MARK // 10000)
    amounts = tuple(net + a * held + b * left + c * right for a, b, c in rows)
    require(len(amounts) == 12 and min(amounts) > 0, "Сценарная стоимость")
    return amounts
