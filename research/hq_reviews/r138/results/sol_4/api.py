"""Целые приказы по условной отметке с точным денежным балансом"""

from dataclasses import dataclass
from fractions import Fraction

V = 100_000
BUY = Fraction(2001, 1_000_000)
SELL = Fraction(1999, 1_000_000)
ONE_CAP = Fraction(1, 10)
STOCK_CAP = Fraction(4, 5)
ZERO = Fraction(0)
VARIANTS = "naive", "safe"


@dataclass(frozen=True)
class Input:
    old: tuple[Fraction, ...]
    exit_weight: Fraction
    goal: tuple[Fraction, ...]
    naive: tuple[Fraction, ...]
    prices: tuple[Fraction | None, ...]

    def missing(self):
        """Три непересекающиеся группы строк без требуемой цены"""
        counts = dict(old_only=0, target_only=0, both=0)
        for old, goal, price in zip(self.old, self.goal, self.prices, strict=True):
            if price is not None or not (old or goal):
                continue
            bucket = "both" if old and goal else "old_only" if old else "target_only"
            counts[bucket] += 1
        return counts


@dataclass(frozen=True)
class Package:
    before: tuple[int, ...]
    target: tuple[int, ...]
    delta: tuple[int, ...]
    buy_mark: Fraction
    linked_sale_mark: Fraction
    forced_sale_mark: Fraction
    opening: Fraction
    paid: Fraction
    free: Fraction
    pending: Fraction
    stock: Fraction
    nav: Fraction
    largest: Fraction

    @property
    def funded(self):
        return self.free >= 0

    @property
    def total_capped(self):
        return self.stock <= STOCK_CAP * self.nav

    @property
    def issue_capped(self):
        return self.largest <= ONE_CAP * self.nav

    @property
    def capped(self):
        return self.total_capped and self.issue_capped

    @property
    def turnover(self):
        return self.buy_mark + self.linked_sale_mark + self.forced_sale_mark

    @property
    def costs(self):
        return BUY * self.buy_mark + SELL * (self.linked_sale_mark + self.forced_sale_mark)


def positive_price(value):
    if value is None:
        return None
    price = Fraction(str(value))
    return price if price > 0 else None


def prepare(u):
    old = tuple(Fraction(str(x)) for x in u["c"])
    exit_weight = Fraction(str(u["e"]))
    goal = tuple(Fraction(str(x)) for x in u["w"])
    naive = tuple(Fraction(str(x)) for x in u["v"])
    prices = tuple(map(positive_price, u["prices"]))
    if not len(old) == len(goal) == len(naive) == len(prices):
        raise ValueError("NOMINAL_SHAPE")
    if min((*old, *goal, *naive, exit_weight)) < 0 or sum(old, exit_weight) > 1:
        raise ValueError("NOMINAL_WEIGHTS")
    if any(v > w for v, w in zip(naive, goal, strict=True)):
        raise ValueError("NOMINAL_TARGET")
    return Input(old, exit_weight, goal, naive, prices)


def whole_quantities(weights, prices):
    return tuple(
        (weight * V) // price if weight else 0
        for weight, price in zip(weights, prices, strict=True)
    )


def round_package(data, variant):
    if variant not in VARIANTS:
        raise ValueError("NOMINAL_VARIANT")
    if any(data.missing().values()):
        return None
    before = whole_quantities(data.old, data.prices)
    kept_mark = tuple(q * price if q else ZERO for q, price in zip(before, data.prices, strict=True))
    weights = data.naive
    if variant == "safe":
        from r138.feed import simple

        rounded_old = tuple(amount / V for amount in kept_mark)
        weights = simple(rounded_old, data.exit_weight, data.goal, exact=True)["v"]
    target = whole_quantities(weights, data.prices)
    delta = tuple(after - old for after, old in zip(target, before, strict=True))
    buy = sum((q * p for q, p in zip(delta, data.prices, strict=True) if q > 0), ZERO)
    linked = sum((-q * p for q, p in zip(delta, data.prices, strict=True) if q < 0), ZERO)
    forced = data.exit_weight * V
    sale = linked + forced
    opening = V - forced - sum(kept_mark)
    paid = (1 + BUY) * buy
    free = opening - paid
    pending = (1 - SELL) * sale
    marks = tuple(q * p if q else ZERO for q, p in zip(target, data.prices, strict=True))
    stock = sum(marks, ZERO)
    nav = V - BUY * buy - SELL * sale
    if nav != free + pending + stock or nav <= 0:
        raise ValueError("NOMINAL_BALANCE")
    return Package(
        before, target, delta, buy, linked, forced, opening, paid, free, pending, stock, nav,
        max(marks, default=ZERO),
    )


def orders(u, variant):
    """Результат контракта на общих наблюдаемых ценах, обязательный выход отдельно"""
    result = round_package(prepare(u), variant)
    if result is None:
        return None
    return {
        "before": result.before, "target": result.target, "delta": result.delta,
        "funded": result.funded, "capped": result.capped,
    }
