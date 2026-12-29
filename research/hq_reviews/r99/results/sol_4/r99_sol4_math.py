"""Точные пороги целой глубины и арифметика условной лестницы"""

from dataclasses import dataclass
from fractions import Fraction

BP = 10_000
CENT_MICRO = 10_000
FEE_BP = 3


def ceiling(numerator: int, denominator: int) -> int:
    return -(-numerator // denominator)


def level_sum(quantity: int, k: int) -> int:
    """Сумма номеров уровней для первых quantity акций"""

    whole, rest = divmod(quantity, k)
    return k * whole * (whole - 1) // 2 + whole * rest


@dataclass(frozen=True)
class Thresholds:
    worst: int
    average: int
    first: int


@dataclass(frozen=True)
class Amounts:
    capacity: int
    covered: int
    full_levels: int | None
    price_micro: int | None
    fee_delta_micro: int | None

    @property
    def total_micro(self) -> int | None:
        if self.price_micro is None or self.fee_delta_micro is None:
            return None
        return self.price_micro + self.fee_delta_micro


@dataclass(frozen=True)
class Ladder:
    close: int
    units: int
    side: int
    limit: int

    def __post_init__(self):
        if self.close <= 0 or self.units <= 0 or self.side not in (-1, 1) or self.limit <= 0 or self.gap < 0:
            raise ValueError("Недопустимая исходная заявка")

    @property
    def gap(self) -> int:
        return self.side * (self.limit - self.close)

    @property
    def tick(self) -> int:
        return ceiling(self.close, BP)

    @property
    def legal_levels(self) -> int:
        cap = min(self.gap, self.close - 1) if self.side < 0 else self.gap
        return 1 + cap // self.tick

    @property
    def nominal_micro(self) -> int:
        return self.close * self.units * CENT_MICRO

    def threshold_depth(self, shares_per_level: int) -> int:
        return ceiling(self.close * shares_per_level, 100)

    def capacity(self, depth: int) -> int:
        if type(depth) is not int or depth < 0:
            raise ValueError("Глубина должна быть неотрицательным целым числом USD")
        return 100 * depth // self.close

    def thresholds(self) -> Thresholds:
        n, h = self.units, self.tick
        worst = ceiling(n, self.legal_levels)
        budget = n * self.gap // h
        # S(n,k) = max_a [a*n - k*a*(a+1)/2] при целых a от 0 до n
        average = max(1, max(ceiling(2 * (a * n - budget), a * (a + 1)) for a in range(1, n + 1)))
        if self.side < 0:
            positive_levels = 1 + (self.close - 1) // h
            average = max(average, ceiling(n, positive_levels))
        return Thresholds(self.threshold_depth(worst), self.threshold_depth(average), self.threshold_depth(n))

    def at(self, depth: int) -> Amounts:
        """Только достаточность объема, без подстановки частичной сделки"""

        k = self.capacity(depth)
        possible = min(self.units, k * self.legal_levels)
        if possible < self.units:
            return Amounts(k, possible, None, None, None)
        step_cents = self.tick * level_sum(self.units, k)
        return Amounts(k, possible, 1 + (self.units - 1) // k,
                       CENT_MICRO * step_cents, FEE_BP * self.side * step_cents)

    def average_witness(self, depth: int) -> dict:
        k = self.capacity(depth)
        if k == 0:
            raise ValueError("Средняя цена не определена при нулевой глубине")
        offset = self.tick * level_sum(self.units, k)
        last_offset = self.tick * ((self.units - 1) // k)
        return {
            "shares_per_level": k,
            "average_cents": str(Fraction(self.close * self.units + self.side * offset, self.units)),
            "last_cents": self.close + self.side * last_offset,
            "average_bp": str(Fraction(BP * offset, self.units * self.close)),
            "last_bp": str(Fraction(BP * last_offset, self.close)),
            "limit_bp": str(Fraction(BP * self.gap, self.close)),
            "last_minus_average_bp": str(Fraction(BP * (last_offset * self.units - offset), self.units * self.close)),
            "limit_breach_bp": str(Fraction(BP * (last_offset - self.gap), self.close)),
            "covered_at_average": self.at(depth).covered,
        }
