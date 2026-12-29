"""Порог условной продажи 100 акций при уже принадлежащем праве"""

from dataclasses import dataclass
from fractions import Fraction
from math import ceil, floor

FEE = Fraction(3, 10_000)
SHARES = 100


@dataclass(frozen=True)
class Threshold:
    status: str
    fraction: Fraction | None = None
    last_cent: int | None = None
    first_bad_cent: int | None = None


@dataclass(frozen=True)
class Sale:
    previous_cents: Fraction
    price_cents: Fraction
    rate_usd: Fraction | None

    def __post_init__(self):
        if self.previous_cents <= 0 or self.price_cents <= 0:
            raise ValueError("Цены должны быть положительными")
        if self.rate_usd is not None and self.rate_usd < 0:
            raise ValueError("Ставка права должна быть неотрицательной")

    @property
    def proceeds_at_zero(self) -> Fraction:
        return self.price_cents * (1 - FEE)

    def change(self, shift: Fraction = Fraction(0)) -> Fraction | None:
        if not 0 <= shift < 1:
            raise ValueError("Доля сдвига должна сохранять положительную цену")
        if self.rate_usd is None:
            return None
        return (
            self.proceeds_at_zero * (1 - shift)
            - self.previous_cents
            + SHARES * self.rate_usd
        )

    def threshold(self) -> Threshold:
        change = self.change()
        if change is None:
            return Threshold("UNKNOWN")
        if change < 0:
            return Threshold("LOSS_AT_ZERO")
        root = change / self.proceeds_at_zero
        last_positive_price = ceil(self.price_cents) - 1
        if root >= 1:
            return Threshold("ALL_POSITIVE_PRICES", last_cent=last_positive_price)
        last = floor(root * self.price_cents)
        first_bad = last + 1 if last < last_positive_price else None
        return Threshold("EQUAL" if root == 0 else "OK", root, last, first_bad)
