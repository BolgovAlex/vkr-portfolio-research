"""Целые количества и точная проверка долей при оценке с правом"""

from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from itertools import product
from math import lcm


type DayKey = tuple[str, str, str]
type IssueKey = tuple[str, str, str, str]
INITIAL_CENTS = 10_000_000
LIMIT_MULTIPLIER = 10
BP = 10_000
METHODS = ("CANDIDATE", "MEAN5", "MED5", "PEERS", "PEERS_EX", "PREV", "PREV_EX")
BASE_METHODS = tuple(method for method in METHODS if not method.endswith("_EX"))
UNKNOWN = -1


@dataclass(frozen=True)
class Issue:
    key: IssueKey
    symbol: str
    previous_cents: Fraction
    model_rate_usd: Fraction | None
    rates_basis: str
    identity: str
    price_status_r86: str
    prices: dict[str, Fraction]

    @property
    def initial_max(self) -> int:
        return INITIAL_CENTS // (LIMIT_MULTIPLIER * self.previous_cents)

    def quote(self, method: str) -> tuple[Fraction | None, str]:
        price = self.prices.get(method.removesuffix("_EX"))
        reasons = []
        if price is None:
            reasons.append("PRICE_UNKNOWN")
        if self.model_rate_usd is None:
            reasons.append("RATE_UNKNOWN")
        if method.endswith("_EX"):
            if price is None or self.model_rate_usd is None:
                return None, "|".join(reasons)
            price -= 100 * self.model_rate_usd
            if price <= 0:
                return None, "NONPOSITIVE_ADJUSTED_PRICE"
        return price, "|".join(reasons)


@dataclass(frozen=True)
class Mark:
    issue: Issue
    price: int | None
    rate: int | None
    previous: int
    reason: str

@dataclass(frozen=True)
class Model:
    method: str
    marks: tuple[Mark, ...]
    scale: int

    @property
    def start(self) -> int:
        return INITIAL_CENTS * self.scale

    def cents(self, amount: int) -> Fraction:
        return Fraction(amount, self.scale)

    def usd(self, amount: int) -> Fraction:
        return Fraction(amount, 100 * self.scale)


def prepare(issues: Sequence[Issue], method: str) -> Model:
    if method not in METHODS:
        raise ValueError(f"неизвестный метод {method}")
    available = [(issue, *issue.quote(method)) for issue in issues]
    scale = lcm(*(value.denominator for issue, price, _ in available
                  for value in (issue.previous_cents, price, issue.model_rate_usd) if value is not None))
    marks = tuple(Mark(issue, int(price * scale) if price is not None else None,
                       int(100 * issue.model_rate_usd * scale) if issue.model_rate_usd is not None else None,
                       int(issue.previous_cents * scale), reason)
                  for issue, price, reason in available)
    return Model(method, marks, scale)


@dataclass(frozen=True)
class Snapshot:
    nav: int
    cash: int
    stocks: tuple[int, ...]
    rights: tuple[int, ...]
    current_mask: int
    old_mask: int
    excess_times_ten: int


def breach_mask(stocks: Sequence[int], nav: int) -> int:
    return sum(1 << i for i, stock in enumerate(stocks) if LIMIT_MULTIPLIER * stock > nav)


def snapshot(model: Model, quantities: tuple[int, ...]) -> Snapshot | None:
    cash = model.start
    stocks, rights = [], []
    for q, mark in zip(quantities, model.marks, strict=True):
        if not 0 <= q <= mark.issue.initial_max:
            raise ValueError("количество вне исходного лимита")
        price, rate = mark.price, mark.rate
        if q == 0:
            stocks.append(0)
            rights.append(0)
        elif price is None or rate is None:
            return None
        else:
            cash -= q * mark.previous
            stocks.append(q * price)
            rights.append(q * rate)
    nav = cash + sum(stocks) + sum(rights)
    current = breach_mask(stocks, nav)
    old = breach_mask(stocks, model.start)
    excess10 = max(0, LIMIT_MULTIPLIER * max(stocks) - nav)
    return Snapshot(nav, cash, tuple(stocks), tuple(rights), current, old, excess10)


@dataclass(frozen=True)
class Bound:
    coefficient: int | None
    rhs: int | None
    rhs_without_other_right: int | None
    raw_max: int | None
    raw_without_other_right: int | None
    maximum: int | None
    without_other_right: int | None
    zero_known: bool
    reason: str


def quantity_bound(model: Model, index: int, others: tuple[int, ...]) -> Bound:
    own = model.marks[index]
    other_without_right = model.start
    other_rights = 0
    for j, (mark, q) in enumerate(zip(model.marks, others, strict=True)):
        if j == index or q == 0:
            continue
        if mark.price is None or mark.rate is None:
            return Bound(None, None, None, None, None, None, None, False, f"{mark.issue.symbol}/{mark.reason}")
        other_without_right += q * (mark.price - mark.previous)
        other_rights += q * mark.rate
    rhs = other_without_right + other_rights
    if own.price is None or own.rate is None:
        return Bound(None, rhs, other_without_right, None, None, None, None, True, own.reason)
    coefficient = (LIMIT_MULTIPLIER - 1) * own.price + own.previous - own.rate
    cap = own.issue.initial_max
    if coefficient <= 0:
        return Bound(coefficient, rhs, other_without_right, None, None, cap, cap, True, "UNBOUNDED_BEFORE_INITIAL_CAP")
    raw, raw_without = rhs // coefficient, other_without_right // coefficient
    return Bound(coefficient, rhs, other_without_right, raw, raw_without, min(cap, raw), min(cap, raw_without), True, "")


@dataclass(frozen=True)
class Example:
    quantities: tuple[int, ...]
    marked: Snapshot


@dataclass(frozen=True)
class Scan:
    model: Model
    states: tuple[int, ...]
    breaches: int
    both_breached: int
    old_only: int
    new_only: int
    max_bp: Example
    max_usd: Example
    max_share: tuple[Example, ...]
    denominator_example: Example | None

    @property
    def known(self) -> int:
        return len(self.states) - self.states.count(UNKNOWN)

    def excess_bp(self) -> Fraction:
        marked = self.max_bp.marked
        return Fraction(BP * marked.excess_times_ten, LIMIT_MULTIPLIER * marked.nav)

    def excess_usd(self) -> Fraction:
        return self.model.usd(self.max_usd.marked.excess_times_ten) / LIMIT_MULTIPLIER


def scan_grid(model: Model, grid: Sequence[tuple[int, ...]]) -> Scan:
    origin = (0,) * len(model.marks)
    start = snapshot(model, origin)
    if start is None:
        raise RuntimeError("нулевой вектор должен иметь известный NAV")
    empty = Example(origin, start)
    max_bp = max_usd = empty
    max_share = [empty] * len(origin)
    states = []
    breaches = both = old_only = new_only = 0
    denominator_example = None
    for quantities in grid:
        marked = snapshot(model, quantities)
        if marked is None:
            states.append(UNKNOWN)
            continue
        states.append(marked.current_mask)
        breaches += bool(marked.current_mask)
        both += marked.current_mask.bit_count() > 1
        old_only += bool(marked.old_mask and not marked.current_mask)
        new_only += bool(marked.current_mask and not marked.old_mask)
        example = Example(quantities, marked)
        if marked.old_mask != marked.current_mask and denominator_example is None:
            denominator_example = example
        if marked.excess_times_ten * max_bp.marked.nav > max_bp.marked.excess_times_ten * marked.nav:
            max_bp = example
        if marked.excess_times_ten > max_usd.marked.excess_times_ten:
            max_usd = example
        for i, best in enumerate(max_share):
            if marked.stocks[i] * best.marked.nav > best.marked.stocks[i] * marked.nav:
                max_share[i] = example
    return Scan(model, tuple(states), breaches, both, old_only, new_only, max_bp, max_usd, tuple(max_share),
                denominator_example)


@dataclass(frozen=True)
class Day:
    key: DayKey
    issues: tuple[Issue, ...]
    grid: tuple[tuple[int, ...], ...]
    methods: tuple[Scan, ...]


def analyze(issues: Sequence[Issue]) -> list[Day]:
    groups: dict[DayKey, list[Issue]] = {}
    for issue in sorted(issues, key=lambda row: row.key):
        year, signal, date, _ = issue.key
        groups.setdefault((year, signal, date), []).append(issue)
    days = []
    for key, group in groups.items():
        grid = tuple(product(*(range(issue.initial_max + 1) for issue in group)))
        methods = tuple(scan_grid(prepare(group, method), grid) for method in METHODS)
        days.append(Day(key, tuple(group), grid, methods))
    return days
