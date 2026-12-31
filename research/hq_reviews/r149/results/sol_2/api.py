"""Множители трех готовых пакетов при нулевой доступности выручки"""

from fractions import Fraction as Q
from math import isfinite, log, log1p


ZERO = Q(0)
EPS = Q(1, 10**10)


def _plans(row):
    plans = row["plans"][0]
    if plans is None:
        return None
    winner = plans["winner"]
    if winner not in ("clip", "ray"):
        raise ValueError("Выбранный контроль")
    return dict(J=plans["best"], K=plans["simple"], W=plans[winner])


def _factor(plan, changes):
    q, cost = plan["q"], plan["cost"]
    invested = sum(q, ZERO)
    if min(q, default=ZERO) < 0 or cost < 0 or invested + cost > 1:
        raise ValueError("Баланс плана")
    if plan.get("stock", invested) != invested or plan.get("cash", 1 - cost - invested) != 1 - cost - invested:
        raise ValueError("Баланс плана")
    factor = 1 - cost
    for value, change in zip(q, changes, strict=True):
        if not value:
            continue
        if change is None or not isfinite(change) or change < -1:
            raise ValueError("Исход удерживаемой бумаги")
        factor += value * Q(change)
    if factor <= 0 or not isfinite(factor):
        raise ValueError("Множитель закрытия")
    return factor


def _factors(plans, row):
    changes = row.get("r")
    if changes is None:
        raise ValueError("Закрытие еще недоступно")
    return {name: _factor(plan, changes) for name, plan in plans.items()}


def _log_gap(left, right):
    delta = float((left - right) / right)
    return log1p(delta) if delta > -0.5 else log(float(left)) - log(float(right))


def evaluate(row):
    """Возвращает J, K и W после закрытия или None при STOP"""
    plans = _plans(row)
    if plans is None:
        return None
    return {name: float(value) for name, value in _factors(plans, row).items()}
