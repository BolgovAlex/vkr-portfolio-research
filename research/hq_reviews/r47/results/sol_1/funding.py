"""Минимальная касса для хронологической последовательности пакетов"""

from dataclasses import dataclass
from fractions import Fraction


ZERO = Fraction()
ONE = Fraction(1)


@dataclass(frozen=True)
class CashEvent:
    operation: str
    key: str
    amount: Fraction


@dataclass(frozen=True)
class Checkpoint:
    event: CashEvent
    cash_delta: Fraction
    reserved: Fraction
    minimum: Fraction


@dataclass(frozen=True)
class Funding:
    minimum: Fraction
    timeline: tuple[Checkpoint, ...]


def minimum_capital(events) -> Funding:
    """Проверить пороги кассы в заданном порядке событий без проводок по счету

    RESERVE блокирует полную сумму. EXECUTE принимает фактический дебет
    и освобождает весь резерв этого пакета. RECEIPT означает уже разрешенное
    поступление и располагается строго в момент его доступности.
    """
    held = {}
    reserved_keys, receipt_keys = set(), set()
    delta, outstanding, minimum = ZERO, ZERO, ZERO
    timeline = []
    for event in events:
        amount = event.amount
        if amount < 0 or not event.key:
            raise ValueError("Ожидается денежная сумма не меньше нуля и ключ события")
        match event.operation:
            case "RESERVE":
                if event.key in reserved_keys:
                    raise ValueError(f"Повтор резерва {event.key}")
                reserved_keys.add(event.key)
                held[event.key] = amount
                outstanding += amount
            case "EXECUTE":
                if event.key not in held or amount > held[event.key]:
                    raise ValueError(f"Дебет без достаточного резерва {event.key}")
                outstanding -= held.pop(event.key)
                delta -= amount
            case "RECEIPT":
                if event.key in receipt_keys:
                    raise ValueError(f"Повтор поступления {event.key}")
                receipt_keys.add(event.key)
                delta += amount
            case _:
                raise ValueError(f"Неизвестный тип денежного события {event.operation}")
        checkpoint = max(ZERO, outstanding - delta)
        minimum = max(minimum, checkpoint)
        timeline.append(Checkpoint(event, delta, outstanding, checkpoint))
    return Funding(minimum, tuple(timeline))


@dataclass(frozen=True)
class Segment:
    left: Fraction
    right: Fraction
    left_included: bool
    right_included: bool
    intercept: Fraction
    slope: Fraction
    binding: str


@dataclass(frozen=True)
class Curve:
    r1: Fraction
    r2: Fraction
    archive_debit: Fraction
    limit_debit: Fraction
    available: Fraction

    def __post_init__(self):
        if min(self.r2, self.available) < ZERO or not ZERO <= self.archive_debit <= self.limit_debit <= self.r1:
            raise ValueError("Неверные резервы, пределы дебета или поступления")

    @property
    def slope(self):
        return self.limit_debit - self.archive_debit

    @property
    def second_intercept(self):
        return self.archive_debit + self.r2 - self.available

    def debit(self, alpha: Fraction | int):
        if not ZERO <= alpha <= ONE:
            raise ValueError("Коэффициент цены должен лежать от 0 до 1")
        return self.archive_debit + self.slope * alpha

    def minimum(self, alpha: Fraction | int):
        return max(self.r1, self.debit(alpha) + self.r2 - self.available)

    def binding(self, alpha: Fraction | int):
        second = self.debit(alpha) + self.r2 - self.available
        if self.r1 == second:
            return "BOTH"
        return "R1" if self.r1 > second else "R2"

    def switch(self):
        if self.slope == 0:
            return None
        alpha = (self.r1 - self.second_intercept) / self.slope
        return alpha if ZERO <= alpha <= ONE else None

    def segments(self):
        switch = self.switch()
        if switch is None:
            binding = self.binding(ZERO)
            intercept = self.second_intercept if binding == "R2" else self.r1
            return [Segment(ZERO, ONE, True, True, intercept, self.slope if binding == "R2" else ZERO, binding)]
        result = []
        if switch > ZERO:
            result.append(Segment(ZERO, switch, True, False, self.r1, ZERO, "R1"))
        result.append(Segment(switch, switch, True, True, self.r1, ZERO, "BOTH"))
        if switch < ONE:
            result.append(Segment(switch, ONE, False, True, self.second_intercept, self.slope, "R2"))
        return result

    def shortfall(self, capital: Fraction) -> tuple[Fraction | None, bool]:
        """Левый конец области нехватки и признак его включенности"""
        if self.minimum(ZERO) > capital:
            return ZERO, True
        if self.minimum(ONE) <= capital:
            return None, False
        return (capital - self.second_intercept) / self.slope, False
