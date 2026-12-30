"""Точные границы проверки лимита при общей цене выпуска."""

from dataclasses import dataclass
from fractions import Fraction
from math import ceil, floor

from api import nominal_pass


@dataclass(frozen=True)
class Boundary:
    direction: str
    adverse: bool
    bp: Fraction
    step_cents: int | None
    tick_bp: Fraction | None

    def within(self, budget):
        return self.bp < budget or (self.bp == budget and not self.adverse)


def threshold(sent, limit, price):
    """Граница величины сдвига в б.п. и первый допустимый шаг от цены в центах."""
    if sent == 0 or price <= 0 or limit <= 0 or (100 * price).denominator != 1:
        raise ValueError("STOP требуется цена R80 в целых центах и ненулевая заявка")
    adverse = nominal_pass(sent, limit, price)
    up = (sent > 0) == adverse
    continuous_cents = 100 * abs(limit - price)
    first = floor(continuous_cents) + 1 if adverse else ceil(continuous_cents)
    possible = up or 100 * price > first
    return Boundary(
        direction="UP" if up else "DOWN",
        adverse=adverse,
        bp=100 * continuous_cents / price,
        step_cents=first if possible else None,
        tick_bp=100 * Fraction(first, 1) / price if possible else None,
    )
