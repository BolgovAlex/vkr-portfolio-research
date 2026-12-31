"""Оценка готового совместного решения относительно выбранного контроля"""

from dataclasses import dataclass
from fractions import Fraction as Q
from math import isfinite, log, log1p


ZERO = Q(0)
EPS = Q(1, 10**10)
LEVELS = (0, 50, 100)


@dataclass(frozen=True)
class Close:
    stock: Q
    movement: Q
    cost: Q

    @property
    def factor(self):
        return 1 - self.cost + self.movement


@dataclass(frozen=True)
class Case:
    status: str
    best: Close | None = None
    control: Close | None = None
    winner: str | None = None
    changed_q: bool = False
    exposure: Q | None = None
    composition: Q | None = None
    costs: Q | None = None


def _plans(row, pct):
    if type(pct) is not int or pct not in LEVELS:
        raise ValueError("Доступность выручки")
    plans = row["plans"][pct]
    if plans is not None and plans["winner"] not in ("clip", "ray"):
        raise ValueError("Выбранный контроль")
    return plans


def _movement(q, rates):
    value = ZERO
    for amount, rate in zip(q, rates, strict=True):
        if not amount:
            continue
        if rate is None:
            return None
        if not isfinite(rate) or rate < -1:
            raise ValueError("Исход удерживаемой бумаги")
        value += amount * Q(rate)
    return value


def _close(plan, rates):
    q, cost = plan["q"], plan["cost"]
    stock = sum(q, ZERO)
    if min(q, default=ZERO) < 0 or cost < 0 or stock + cost > 1:
        raise ValueError("Номиналы или деньги после расходов")
    if stock != plan.get("stock", stock) or 1 - cost - stock != plan.get("cash", 1 - cost - stock):
        raise ValueError("Баланс плана")
    movement = _movement(q, rates)
    if movement is None:
        return None
    close = Close(stock, movement, cost)
    if close.factor <= 0:
        raise ValueError("Неположительный множитель")
    return close


def _case(row, pct):
    plans = _plans(row, pct)
    if plans is None:
        return Case("STOP")
    winner = plans["winner"]
    chosen, reference = plans["best"], plans[winner]
    rates = row.get("r")
    if rates is None:
        rates = (None,) * len(chosen["q"])
    best, control = (_close(plan, rates) for plan in (chosen, reference))
    if best is None or control is None:
        return Case("UNKNOWN", winner=winner)
    if best.stock < control.stock:
        raise ValueError("Совместный номинал ниже допустимого контроля")

    midpoint = best.stock * control.movement / control.stock if control.stock else best.movement
    exposure = midpoint - control.movement
    composition = best.movement - midpoint
    costs = control.cost - best.cost
    if exposure + composition + costs != best.factor - control.factor:
        raise ValueError("Сверка разложения")
    return Case("OK", best, control, winner, tuple(chosen["q"]) != tuple(reference["q"]),
                exposure, composition, costs)


def _log_gap(best, control):
    relative = float((best - control) / control)
    return log1p(relative) if relative > -0.5 else log(float(best)) - log(float(control))


def evaluate(row, pct):
    """Месячный лог-разрыв и три вклада в простой доходности"""
    case = _case(row, pct)
    if case.status != "OK":
        return dict(status=case.status, log_gap=None, exposure=None, composition=None, costs=None)
    return dict(status="OK", log_gap=_log_gap(case.best.factor, case.control.factor),
                exposure=float(case.exposure), composition=float(case.composition), costs=float(case.costs))
