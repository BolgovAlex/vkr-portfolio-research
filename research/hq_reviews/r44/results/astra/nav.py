"""Чистые функции над искусственными ценами и неизменяемыми позициями"""
from dataclasses import dataclass
from fractions import Fraction as Q

SCOPE = "SYNTHETIC_ONLY"
BOOKS = "HBM"
METRICS = (*BOOKS, "B-H", "B-M", "H-M")
CASES = ("MARK", "TOUCH", "NONE", "BUY_ONLY", "SELL_ONLY")
FEE = Q(3, 10000)


def require(ok, label):
    if not ok:
        raise ValueError(f"STOP {label}")


@dataclass(frozen=True)
class Range:
    mark: int
    limit: int
    side: str

    def __post_init__(self):
        require((self.side == "BUY" and 0 < self.mark <= self.limit)
                or (self.side == "SELL" and self.mark >= self.limit > 1), "range")

    @property
    def none(self):
        return self.limit + (1 if self.side == "BUY" else -1)

    def candidates(self):
        return sorted({self.mark, self.limit, self.none})

    def check(self, cents):
        require(type(cents) is int and min(self.mark, self.none) <= cents <= max(self.mark, self.none),
                "price outside synthetic range")


@dataclass(frozen=True)
class Position:
    held: int = 0
    change: int = 0

    def __post_init__(self):
        require(self.held >= 0 and self.held+self.change >= 0, "shares")


@dataclass(frozen=True)
class Book:
    nav: Q
    cash: Q
    rights: Q
    credit: Q
    reserve: Q
    positions: dict


def fill(change, cents, limit):
    if (change > 0 and cents <= limit) or (change < 0 and cents >= limit):
        return change
    return 0


def delta(position, domain, cents):
    """Переоценка исходных акций минус комиссия прошедшего объема"""
    domain.check(cents)
    done = fill(position.change, cents, domain.limit)
    return Q(position.held*(cents-domain.mark), 100) - FEE*Q(abs(done)*cents, 100)


def metric(name, values):
    a, _, b = name.partition("-")
    return values[a] - values[b] if b else values[a]


def extrema(books, domains):
    """На общей цене сначала вычитаем вклады, потом выбираем крайние значения"""
    initial = {m: b.nav for m, b in books.items()}
    terms = {}
    for sid, domain in sorted(domains.items()):
        terms[sid] = {p: {m: delta(b.positions.get(sid, Position()), domain, p)
                          for m, b in books.items()} for p in domain.candidates()}
    limits, vectors, details = {}, {}, []
    for name in METRICS:
        low = high = metric(name, initial)
        first, last = {}, {}
        for sid, prices in terms.items():
            contribution = {p: metric(name, changes) for p, changes in prices.items()}
            first[sid] = min(contribution, key=contribution.__getitem__)
            last[sid] = max(contribution, key=contribution.__getitem__)
            low += contribution[first[sid]]
            high += contribution[last[sid]]
            d = domains[sid]
            details.append(dict(metric=name, security_id=sid, mark_delta_usd=contribution[d.mark],
                                touch_delta_usd=contribution[d.limit], none_delta_usd=contribution[d.none],
                                scope=SCOPE))
        limits[name] = (low, high)
        vectors[name, "MIN"] = first
        vectors[name, "MAX"] = last
    return limits, vectors, details


def reconcile(book, domains, prices, mode):
    """Второй способ оценки, без проводок и создания нового состояния"""
    if mode == "STRICT":
        return {"status": "STOP", "scope": SCOPE, "submission": "STOP", "price_reads": 0}
    require(mode in ("KEEP", "PLAN_CLOSE") and prices.keys() == domains.keys(), "mode or vector")
    buys = sales = equity = change = Q(0)
    for sid, position in book.positions.items():
        d, p = domains[sid], prices[sid]
        change += delta(position, d, p)
        done = fill(position.change, p, d.limit)
        buys += Q(max(0, done)*p, 100)
        sales += Q(max(0, -done)*p, 100)
        equity += Q((position.held+done)*p, 100)
    paid, proceeds = buys*(1+FEE), sales*(1-FEE)
    transfer = book.credit if mode == "PLAN_CLOSE" else Q(0)
    released = book.reserve-paid
    require(0 <= paid <= book.reserve <= book.cash and 0 <= transfer <= book.rights, "funding")
    cash_close = book.cash-book.reserve+released+transfer
    rights_close = book.rights-transfer
    total = cash_close+proceeds+rights_close+equity
    require(total == book.nav+change, "NAV identity")
    return dict(paid_usd=paid, released_usd=released, proceeds_usd=proceeds, fee_usd=(buys+sales)*FEE,
                fe_transfer_usd=transfer, cash_close_usd=cash_close, rights_close_usd=rights_close,
                equity_usd=equity, nav_by_balance_usd=total, nav_by_delta_usd=book.nav+change,
                residual_usd=total-book.nav-change, scope=SCOPE, submission="STOP", actual_execution="UNKNOWN",
                actual_available="UNKNOWN")
