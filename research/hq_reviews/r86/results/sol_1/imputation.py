"""Оценки по прошлым ценам и точная граница ошибки оценки счета"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction


METHODS = ("PREV", "MEAN5", "MED5")
PRICE_TO_BP = 10_000
ISSUE_CAP = Fraction(1, 10)
TOTAL_CAP = Fraction(4, 5)
FULL_CAP_SLOTS = int(TOTAL_CAP / ISSUE_CAP)


@dataclass(frozen=True)
class Prior:
    previous: int | None
    sum_five: int | None
    median: int | None
    reason: str

    def prices(self) -> dict[str, int | Fraction | None]:
        return {
            "PREV": self.previous,
            "MEAN5": Fraction(self.sum_five, 5) if self.sum_five is not None else None,
            "MED5": self.median,
        }


def estimate_prior(history: Sequence[int | None]) -> Prior:
    """Принять непосредственно предшествующие слоты от раннего к позднему"""
    last = history[-5:]
    if any(value is not None and (type(value) is not int or value <= 0) for value in last):
        raise ValueError("известная цена должна быть положительным целым числом центов")
    previous = last[-1] if last else None
    if len(last) < 5:
        return Prior(previous, None, None, "INSUFFICIENT_HISTORY")
    known = sorted(value for value in last if value is not None)
    if len(known) < 5:
        return Prior(previous, None, None, "MISSING_HISTORY")
    return Prior(previous, sum(known), known[2], "OK")


def signed_error_bp(estimate: int | Fraction, truth_cents: int) -> Fraction:
    return PRICE_TO_BP * (Fraction(estimate) / truth_cents - 1)


@dataclass(frozen=True)
class AccountBound:
    up: Fraction
    down: Fraction
    up_ids: tuple[str, ...]
    down_ids: tuple[str, ...]

    @property
    def absolute(self) -> Fraction:
        return max(self.up, self.down)

    @property
    def direction(self) -> str:
        if not self.absolute:
            return "ZERO"
        return "UP" if self.up >= self.down else "DOWN"


def account_error_bound(errors_bp: Mapping[str, Fraction]) -> AccountBound:
    """Ограничить подписанную ошибку при 10% на выпуск и 80% на сумму"""
    uppers = sorted(((sid, value) for sid, value in errors_bp.items() if value > 0),
                    key=lambda item: (-item[1], item[0]))[:FULL_CAP_SLOTS]
    lowers = sorted(((sid, value) for sid, value in errors_bp.items() if value < 0),
                    key=lambda item: (item[1], item[0]))[:FULL_CAP_SLOTS]
    up = ISSUE_CAP * sum(value for _, value in uppers)
    down = -ISSUE_CAP * sum(value for _, value in lowers)
    return AccountBound(up, down, tuple(sid for sid, _ in uppers), tuple(sid for sid, _ in lowers))
