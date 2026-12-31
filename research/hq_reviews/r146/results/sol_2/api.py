"""Оценка готовых планов при наблюдаемом закрытии"""

from dataclasses import dataclass
from fractions import Fraction as Q
from math import isfinite, log, log1p, ulp


ZERO = Q(0)
FEE = Q(1, 1000)
LIMIT = Q(-1, 4)
EPS = Q(1, 10**10)


@dataclass(frozen=True)
class Stock:
    initial: Q
    movement: Q | None
    severe: int
    radius: Q


@dataclass(frozen=True)
class Close:
    cash: Q
    stock: Q
    radius: Q

    @property
    def factor(self):
        return self.cash + self.stock


@dataclass(frozen=True)
class Case:
    status: str
    guard: Close | None = None
    cap: Close | None = None
    wipe: Close | None = None
    outside: bool | None = None
    due_deficit: Q | None = None
    exit_deficit: Q | None = None


def _stock(row):
    initial = sum(row["x"], ZERO)
    returns = row.get("r")
    if returns is None:
        return Stock(initial, None, 0, ZERO)
    movement, radius, severe, missing = ZERO, ZERO, 0, False
    for value, move in zip(row["x"], returns, strict=True):
        if not value:
            continue
        if move is None:
            missing = True
            continue
        if not isfinite(move) or move < -1:
            raise ValueError("Исход удерживаемой бумаги")
        rate = Q(move)
        movement += value * rate
        severe += int(rate < LIMIT)
        if isinstance(move, float):
            radius += value * Q(ulp(move)) / 2
    return Stock(initial, None if missing else movement, severe, radius)


def _close(plan, stock):
    if plan is None:
        return None
    scale = plan["scale"]
    if scale and stock.initial and stock.movement is None:
        return None
    value = scale * (stock.initial + (stock.movement or ZERO))
    close = Close(plan["cash"], value, scale * stock.radius)
    if close.cash < 0 or value < 0 or close.factor <= 0:
        raise ValueError("Множитель закрытия")
    return close


def _case(row, stock=None):
    status = row["status"]
    if status == "STOP":
        if row.get("guard") is not None:
            raise ValueError("План при STOP")
        return Case("STOP")
    if status not in ("FULL", "CUT") or row["guard"] is None:
        raise ValueError("Статус защиты")

    stock = _stock(row) if stock is None else stock
    guard = _close(row["guard"], stock)
    if guard is None:
        return Case("UNKNOWN")
    cap, wipe = (_close(row[key], stock) for key in ("cap", "wipe"))
    outside = bool(row["guard"]["scale"] and stock.severe > 1)
    due = row["due"] - guard.factor
    exit_deficit = row["remaining"] - guard.cash - (1 - FEE) * guard.stock
    return Case(status, guard, cap, wipe, outside, due, exit_deficit)


def _log_gap(guard, control):
    if control is None:
        return None
    relative = float((guard.factor - control.factor) / control.factor)
    if relative <= -0.5:
        return log(float(guard.factor)) - log(float(control.factor))
    return log1p(relative)


def evaluate(row):
    """Месячный множитель, парные лог-разрывы и недостача защиты"""
    case = _case(row)
    if case.guard is None:
        return dict(status=case.status, factor=None, log_cap=None, log_wipe=None,
                    outside=None, shortfall=None)
    return dict(status=case.status, factor=float(case.guard.factor),
                log_cap=_log_gap(case.guard, case.cap), log_wipe=_log_gap(case.guard, case.wipe),
                outside=case.outside, shortfall=float(max(ZERO, case.due_deficit, case.exit_deficit)))
