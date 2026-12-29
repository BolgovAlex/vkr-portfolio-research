"""Точная арифметика издержек и покрытия резерва"""

from dataclasses import dataclass
from decimal import Decimal, localcontext
from fractions import Fraction

ZERO = Fraction(0)
BP = 10_000
RATES = (0, 3, 5, 10, 25, 50)
ARCHIVE = Fraction(3, BP)
PRACTICAL = Fraction(1005, 1000)
DRAWDOWN_CAP = Fraction(5, 100)
PRECISION = 72


@dataclass(frozen=True)
class Issue:
    status: str
    reason: str


def combined(*issues: Issue | None) -> Issue | None:
    present = [issue for issue in issues if issue is not None]
    if not present:
        return None
    status = "STOP" if any(item.status == "STOP" for item in present) else "UNKNOWN"
    return Issue(status, "|".join(dict.fromkeys(item.reason for item in present)))


def known_sum(values):
    total = ZERO
    for value in values:
        if value is None:
            return None
        total += value
    return total


def exact(value) -> str:
    return "" if value is None else str(value)


def log_monthly_bp(relative: Fraction, months: int = 12) -> Decimal:
    """Средняя парная логарифмическая разность в б.п. за месяц"""

    with localcontext() as ctx:
        ctx.prec = PRECISION
        ratio = Decimal(relative.numerator) / Decimal(relative.denominator)
        return ratio.ln() * Decimal(BP) / Decimal(months)


def practical_band(relative: Fraction) -> str:
    if relative > PRACTICAL:
        return "ABOVE_POSITIVE"
    if relative == PRACTICAL:
        return "AT_POSITIVE"
    if relative < 1 / PRACTICAL:
        return "BELOW_NEGATIVE"
    if relative == 1 / PRACTICAL:
        return "AT_NEGATIVE"
    return "BETWEEN"


@dataclass(frozen=True)
class Totals:
    buy: Fraction = ZERO
    sell: Fraction = ZERO
    fees: Fraction = ZERO

    @property
    def gross(self) -> Fraction:
        return self.buy + self.sell

    def plus(self, batch: "Totals") -> "Totals":
        return Totals(self.buy + batch.buy, self.sell + batch.sell, self.fees + batch.fees)

    def correction(self, rate: Fraction) -> Fraction:
        return self.fees - rate * self.gross


@dataclass(frozen=True)
class CashLine:
    signal: str
    original_cash: Fraction
    limit_buy: Fraction
    prior: Totals

    @property
    def intercept(self) -> Fraction:
        return self.original_cash + self.prior.fees - self.limit_buy

    @property
    def slope(self) -> Fraction:
        return self.prior.gross + self.limit_buy

    def available(self, rate: Fraction) -> Fraction:
        return self.original_cash + self.prior.correction(rate)

    def reserve(self, rate: Fraction) -> Fraction:
        return self.limit_buy * (1 + rate)

    def margin(self, rate: Fraction) -> Fraction:
        return self.intercept - rate * self.slope


@dataclass(frozen=True)
class CashBound:
    kind: str
    upper: Fraction | None
    binding: tuple[str, ...]


def cash_bound(lines: list[CashLine], complete: bool) -> CashBound:
    """Пересечение неравенств на неотрицательных ставках"""

    impossible = tuple(line.signal for line in lines if line.intercept < 0)
    if impossible:
        return CashBound("EMPTY", None, impossible)
    if not complete:
        return CashBound("UNKNOWN", None, ())
    ratios = [(line.intercept / line.slope, line.signal) for line in lines if line.slope > 0]
    if not ratios:
        return CashBound("UNBOUNDED", None, ())
    limit = min(value for value, _ in ratios)
    return CashBound("CAPPED", limit, tuple(day for value, day in ratios if value == limit))


@dataclass(frozen=True)
class Drawdown:
    value: Fraction
    peak: str
    trough: str


def drawdown(values: list[tuple[str, Fraction]]) -> Drawdown:
    """С начала года и с первой парой дат при равных максимумах"""

    start, maximum = values[0]
    peak = start
    best = Drawdown(ZERO, start, start)
    for day, value in values:
        if value <= 0:
            raise ValueError(f"Неположительная стоимость на {day}")
        if value > maximum:
            maximum, peak = value, day
        drop = 1 - value / maximum
        if drop > best.value:
            best = Drawdown(drop, peak, day)
    return best
