"""Вымышленные счета и общий перебор допустимых целых пакетов TEST"""

from dataclasses import dataclass
from itertools import product
from math import prod

N = 9
LABELS = tuple(f"U{i + 1}" for i in range(N))
CENT = 10_000_000
USD = 100 * CENT
LIMIT = 50_000
ZERO = (0,) * N
PRICES = (46000, 47000, 48000, 49000, 46500, 47500, 48500, 45500, 49500)
FRONT = (0, 0, 0, 2, 2, 2, 2, 2, 2)


@dataclass(frozen=True)
class Book:
    name: str
    price: tuple
    qty: tuple
    cash: int
    pending: int
    rights: int
    H: tuple
    B: tuple

    @property
    def nav(self):
        return self.cash + self.pending + self.rights + value(self.price, self.qty)

    @property
    def limits(self):
        nav = self.nav
        return tuple(nav // (10 * CENT * p) for p in self.price)


@dataclass(frozen=True)
class Order:
    q: tuple
    buy: tuple
    sell: tuple
    turn: int
    debit: int
    credit: int
    fee: int
    slip: int
    nav: int
    stock: int
    largest: int
    free: int

    @property
    def ok(self):
        return (
            self.free >= 0
            and self.nav > 0
            and 5 * self.stock <= 4 * self.nav
            and 10 * self.largest <= self.nav
        )


def value(price, q):
    return sum(a * b for a, b in zip(price, q, strict=True)) * CENT


def vector(v, minimum=0):
    return (
        type(v) is tuple
        and len(v) == N
        and all(type(x) is int and x >= minimum for x in v)
    )


def validate(s):
    if not isinstance(s, Book) or not isinstance(s.name, str) or not s.name:
        raise ValueError("STOP счет")
    if not vector(s.price, 1) or not vector(s.qty):
        raise ValueError("STOP цены или остатки")
    if (
        not all(type(v) is int and v >= 0 for v in (s.cash, s.pending, s.rights))
        or s.nav <= 0
    ):
        raise ValueError("STOP деньги")
    for mat in (s.H, s.B):
        if (
            type(mat) is not tuple
            or len(mat) != 12
            or not all(vector(r, -9999) for r in mat)
        ):
            raise ValueError("STOP сценарии")
    if prod(k + 1 for k in s.limits) > LIMIT:
        raise ValueError("STOP размер перебора")
    return s


def order(s, q):
    """Расчет при сдвиге цены 10 б.п. и комиссии на фактическую сумму"""
    if not vector(q):
        raise ValueError("STOP количество")
    diff = tuple(a - b for a, b in zip(q, s.qty, strict=True))
    buy = tuple(max(0, a) for a in diff)
    sell = tuple(max(0, -a) for a in diff)
    plus = value(s.price, buy)
    minus = value(s.price, sell)
    paid = plus * 1001 // 1000
    received = minus * 999 // 1000
    fee = (paid + received) // 1000
    slip = (plus + minus) // 1000
    amounts = tuple(a * b * CENT for a, b in zip(s.price, q, strict=True))
    return Order(
        q,
        buy,
        sell,
        plus + minus,
        paid + paid // 1000,
        received - received // 1000,
        fee,
        slip,
        s.nav - fee - slip,
        sum(amounts),
        max(amounts),
        s.cash - paid - paid // 1000,
    )


def feasible(s):
    """Все допустимые цели в лексикографическом порядке"""
    validate(s)
    for q in product(*(range(k + 1) for k in s.limits)):
        packet = order(s, q)
        if packet.ok:
            yield packet


def wealth(s, p, model):
    if model not in ("H", "B"):
        raise ValueError("STOP модель")
    scaled = tuple(x * y * (CENT // 10000) for x, y in zip(s.price, p.q, strict=True))
    amounts = tuple(
        p.nav + sum(a * b for a, b in zip(scaled, row, strict=True))
        for row in getattr(s, model)
    )
    if min(amounts) <= 0:
        raise ValueError("STOP множитель")
    return amounts


def reference(s):
    """Общий фиксированный ориентир кассы и исполнения до объединения модулей"""

    def key(p):
        return sum(abs(a - b) for a, b in zip(FRONT, p.q, strict=True)), p.turn, p.q

    return min(feasible(s), key=key, default=None)


def scenarios(mu):
    """Шесть пар равновероятных отклонений с нулевым средним"""
    common = (1200, 600, 300, -450, 1700, 800)
    return tuple(
        tuple(
            m
            + sign
            * (common[j] + ((i * 3 + j * 5) % 9 - 4) * 165 + ((i - j) % 3 - 1) * 420)
            for i, m in enumerate(mu)
        )
        for j in range(6)
        for sign in (-1, 1)
    )


def cases():
    enter = (240, 190, 170, 135, 90, 75, 60, 55, 30)
    rotate = (-320, -170, -70, 240, 180, 190, 130, 80, 40)
    held = (2, 2, 2, 2, 2, 1, 0, 1, 0)

    def make(name, qty, h, b, *, price=PRICES, pending=0, rights=0):
        cash = 10_000 * USD - value(price, qty) - (pending + rights) * CENT
        return validate(
            Book(
                name,
                price,
                qty,
                cash,
                pending * CENT,
                rights * CENT,
                scenarios(h),
                scenarios(b),
            )
        )

    second = (-250, -120, -65, 245, 210, 165, 115, 95, 50)
    return (
        make("start", ZERO, enter, (225, 185, 160, 148, 85, 80, 49, 67, 40)),
        make("rotate", held, rotate, second, rights=4200),
        make("delayed", held, rotate, second, rights=4200, pending=378000),
        make(
            "conflict",
            ZERO,
            (650, 600, 550, 500, -400, -450, -500, -550, -600),
            (-650, -600, -550, -500, 400, 450, 500, 550, 600),
        ),
        make(
            "edge",
            (3, 2, 1, 1, 1, 0, 0, 0, 0),
            enter,
            enter,
            price=(50000, *PRICES[1:]),
            pending=70000,
            rights=1700,
        ),
        make("quiet", (1, 1, 1, 0, 0, 0, 0, 0, 0), (0,) * N, (0,) * N),
    )


def following(s):
    """Следующий сигнал и права после сделок, только для перехода счета"""
    shifts = (110, -135, 80, 240, -310, 55, 270, -110, 90)
    prices = tuple(p + d for p, d in zip(s.price, shifts, strict=True))
    dividend = (0, 70, 0, 0, 100, 0, 50, 0, 0)
    h = scenarios((160, 120, 70, 20, -90, 100, 210, 240, 130))
    b = scenarios((180, 95, 50, 65, -60, 110, 190, 230, 120))
    return prices, dividend, h, b


VARIANTS = ("full", "short_buy", "short_sale")


def fills(p, variant):
    """Заданные исполнения TEST, пропускаем одну акцию первого непустого приказа"""
    if variant == "full":
        return p.sell, p.buy
    if variant not in VARIANTS:
        raise ValueError("STOP вариант")
    side = list(p.buy if variant == "short_buy" else p.sell)
    i = next((k for k, x in enumerate(side) if x), None)
    if i is None:
        return None
    side[i] -= 1
    return (p.sell, tuple(side)) if variant == "short_buy" else (tuple(side), ZERO)
