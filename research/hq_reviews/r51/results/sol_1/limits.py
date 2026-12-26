"""Замкнутые интервалы по двум линейным нормам"""

from dataclasses import dataclass
from fractions import Fraction


ZERO = Fraction(0)
ONE = Fraction(1)


@dataclass(frozen=True)
class Constraint:
    model: str
    day: str
    rule: str
    security_id: str | None
    symbol: str | None
    intercept: int
    slope: int

    @property
    def key(self):
        return f"{self.model}@{self.day}:{self.security_id or 'EQUITY'}"


@dataclass(frozen=True)
class Interval:
    low: Fraction
    high: Fraction
    lower: tuple[str, ...]
    upper: tuple[str, ...]
    impossible: tuple[str, ...]

    @property
    def feasible(self):
        return not self.impossible and self.low <= self.high

    @property
    def label(self):
        return f"[{self.low},{self.high}]" if self.feasible else "EMPTY"

    @property
    def reason(self):
        if self.impossible:
            return "NEGATIVE_CONSTANT"
        return None if self.feasible else "LOW_ABOVE_HIGH"


def rules(model, day, positions, exit_state, full_state):
    start = 4 * exit_state.nav - 5 * exit_state.equity
    end = 4 * full_state.nav - 5 * full_state.equity
    yield Constraint(model, day, "80", None, None, start, end - start)
    for sid, position in positions.items():
        start = exit_state.nav - 10 * exit_state.values[sid]
        end = full_state.nav - 10 * full_state.values[sid]
        yield Constraint(model, day, "10", sid, position.symbol, start, end - start)


def solve(constraints):
    lower, upper = ("X_GE_0",), ("X_LE_1",)
    low, high = ZERO, ONE
    impossible = []
    for condition in constraints:
        slope = condition.slope
        if not slope:
            if condition.intercept < 0:
                impossible.append(condition.key)
            continue
        boundary = Fraction(-condition.intercept, slope)
        if slope > 0:
            if boundary > low:
                low, lower = boundary, (condition.key,)
            elif boundary == low:
                lower += (condition.key,)
        elif boundary < high:
            high, upper = boundary, (condition.key,)
        elif boundary == high:
            upper += (condition.key,)
    return Interval(low, high, lower, upper, tuple(impossible))


def ordered_effect(slope, interval):
    if not interval.feasible:
        return None, None, None, None
    start, end = interval.low, interval.high
    at_low, at_high = (start, end) if slope >= 0 else (end, start)
    return at_low * slope, at_high * slope, at_low, at_high


def strictly_positive(slope, interval):
    if not interval.feasible or slope <= 0 or interval.high <= 0:
        return "EMPTY"
    return f"(0,{interval.high}]" if interval.low == 0 else interval.label
