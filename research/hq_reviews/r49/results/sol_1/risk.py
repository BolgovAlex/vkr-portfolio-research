"""Точные границы концентрации при независимых относительных сдвигах цен"""

from dataclasses import dataclass
from fractions import Fraction


ZERO = Fraction()
ONE = Fraction(1)


@dataclass(frozen=True)
class Limits:
    equity: int | Fraction
    nav: int | Fraction
    slack80: Fraction
    slack10: Fraction
    tightest: tuple[str, ...]


def limits(values, fixed):
    largest = max(values.values())
    equity = sum(values.values())
    nav = fixed + equity
    tightest = tuple(sorted(sid for sid, value in values.items() if value == largest))
    return Limits(equity, nav, (4 * nav - 5 * equity) / Fraction(5),
                  (nav - 10 * largest) / Fraction(10), tightest)


@dataclass(frozen=True)
class Radius:
    status: str
    radius: Fraction | None
    bound80: Fraction | None
    bound10: Fraction | None
    binding: tuple[str, ...]
    worst80_at_one: Fraction
    worst10_at_one: Fraction


def robust_radius(values: dict[str, int], fixed: int) -> Radius:
    center = limits(values, fixed)
    if fixed < 0 or any(value < 0 for value in values.values()):
        raise ValueError("Отрицательная денежная статья или оценка позиции")
    largest = max(values.values())
    slope80 = Fraction(center.equity, 5)
    slope10 = Fraction(center.equity + 8 * largest, 10)
    bound80 = center.slack80 / slope80 if slope80 else None
    bound10 = center.slack10 / slope10 if slope10 else None
    worst80, worst10 = center.slack80 - slope80, center.slack10 - slope10
    caps = (("80", bound80), ("10", bound10))
    if center.nav == 0:
        return Radius("UNKNOWN", None, bound80, bound10, (), worst80, worst10)
    failing = tuple(name for name, value in (("80", center.slack80), ("10", center.slack10)) if value < 0)
    if failing:
        return Radius("CENTER_VIOLATION", None, bound80, bound10, failing, worst80, worst10)
    radius = min((ONE, *(bound for _, bound in caps if bound is not None)))
    binding = tuple(name for name, bound in caps if bound == radius)
    status = "POINT_ONLY" if radius == ZERO else "FULL_RANGE" if radius == ONE else "BOUNDED"
    return Radius(status, radius, bound80, bound10, binding, worst80, worst10)


def witness(values, fixed, result):
    """По одному достигающему углу для каждой определяющей нормы"""
    out = []
    center = limits(values, fixed)
    nonzero = sorted(sid for sid, value in values.items() if value)
    target = center.tightest[0]
    chosen = result.binding or (("80", "10") if result.status == "FULL_RANGE" else ())
    for cap in chosen:
        up = nonzero if cap == "80" else [target] if values[target] else []
        down = [] if cap == "80" else [sid for sid in nonzero if sid != target]

        def at(x):
            moved = {sid: value * (1 + x if sid in up else 1 - x if sid in down else 1)
                     for sid, value in values.items()}
            score = limits(moved, fixed)
            return score.slack80 if cap == "80" else Fraction(score.nav, 10) - moved[target]

        radius = result.radius if result.radius is not None else ZERO
        failing_radius = None
        if result.status == "CENTER_VIOLATION":
            failing_radius = ZERO
        elif radius < ONE:
            failing_radius = (radius + 1) / 2
        out.append(dict(
            limit=cap, security_id=target if cap == "10" else None,
            up=up, down=down, boundary=str(radius), slack_at_boundary=str(at(radius)),
            violating_radius=str(failing_radius) if failing_radius is not None else None,
            violating_slack=str(at(failing_radius)) if failing_radius is not None else None,
        ))
    return out
