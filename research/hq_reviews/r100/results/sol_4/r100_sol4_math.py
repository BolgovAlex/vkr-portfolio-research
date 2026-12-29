"""Однократная гипотетическая продажа и точное сравнение оценок"""

from dataclasses import dataclass
from decimal import Decimal, localcontext
from fractions import Fraction

BP = 10_000
SLIPPAGE = (0, 10, 50, 100, 500)
FEES = (0, 3, 5, 10, 25, 50)
DEMO_RATES = (10, 3)
START = Fraction(100_000 * 1_000_000)
PRACTICAL = Fraction(201, 200)


@dataclass(frozen=True)
class Exit:
    slip: Fraction
    gross: Fraction
    fee: Fraction
    net: Fraction
    overstatement: Fraction

    @property
    def loss(self) -> Fraction:
        return self.slip + self.fee


def liquidate(stocks: Fraction, b: int, f: int) -> Exit:
    """Скидка с отметки, комиссия с оставшегося номинала"""

    if stocks < 0 or not (0 <= b < BP and 0 <= f < BP):
        raise ValueError("Непригодный номинал или ставка")
    slip = stocks * Fraction(b, BP)
    gross = stocks - slip
    fee = gross * Fraction(f, BP)
    return Exit(slip, gross, fee, gross - fee, slip * Fraction(f, BP))


def ratio(numerator: Fraction | None, denominator: Fraction | None) -> Fraction | None:
    if numerator is None or denominator is None or numerator <= 0 or denominator <= 0:
        return None
    return numerator / denominator


def log_bp(value: Fraction | None) -> str:
    if value is None:
        return ""
    with localcontext() as ctx:
        ctx.prec = 72
        decimal = Decimal(value.numerator) / Decimal(value.denominator)
        return format(BP * decimal.ln(), ".12f")


def band(value: Fraction | None) -> str:
    if value is None:
        return "UNKNOWN"
    if value >= PRACTICAL:
        return "POSITIVE_THRESHOLD"
    if value <= 1 / PRACTICAL:
        return "NEGATIVE_THRESHOLD"
    return "BETWEEN"


def text(value) -> str:
    return "" if value is None else str(value)
