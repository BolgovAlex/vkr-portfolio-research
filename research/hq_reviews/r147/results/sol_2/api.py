"""Парная оценка потолка и пропорционального сокращения"""

from dataclasses import dataclass
from fractions import Fraction as Q
from math import isfinite, log, log1p


ZERO = Q(0)
EPS = Q(1, 10**10)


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
    clip: Close | None = None
    ray: Close | None = None
    exposure: Q | None = None
    composition: Q | None = None
    costs: Q | None = None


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
    q = plan["q"]
    stock = sum(q, ZERO)
    cost = plan["cost"]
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


def _case(row):
    status = row["status"]
    if status == "STOP":
        if row.get("clip") is not None or row.get("ray") is not None:
            raise ValueError("Пакет при STOP")
        return Case("STOP")
    if status not in ("FULL", "CUT") or row["clip"] is None or row["ray"] is None:
        raise ValueError("Допуск пары")

    rates = row.get("r")
    if rates is None:
        rates = (None,) * len(row["ray"]["q"])
    clip, ray = (_close(row[key], rates) for key in ("clip", "ray"))
    if clip is None or ray is None:
        return Case("UNKNOWN")
    if clip.stock < ray.stock:
        raise ValueError("Номинал потолка ниже пропорционального")

    reference = clip.stock * ray.movement / ray.stock if ray.stock else ZERO
    exposure = reference - ray.movement
    composition = clip.movement - reference
    costs = ray.cost - clip.cost
    if exposure + composition + costs != clip.factor - ray.factor:
        raise ValueError("Сверка разложения")
    return Case(status, clip, ray, exposure, composition, costs)


def _log_gap(clip, ray):
    relative = float((clip - ray) / ray)
    return log1p(relative) if relative > -0.5 else log(float(clip)) - log(float(ray))


def evaluate(row):
    """Натуральный лог-разрыв и три вклада в простой доходности"""
    case = _case(row)
    if case.clip is None:
        return dict(status=case.status, log_gap=None, exposure=None, composition=None, costs=None)
    return dict(status=case.status, log_gap=_log_gap(case.clip.factor, case.ray.factor),
                exposure=float(case.exposure), composition=float(case.composition), costs=float(case.costs))
