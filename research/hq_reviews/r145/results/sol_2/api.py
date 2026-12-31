"""Оценка двух уже зафиксированных планов на одном закрытии"""

from fractions import Fraction
from math import fsum, isfinite, log, log1p


ZERO = Fraction(0)
TOL = 1e-10
FIELDS = ("factor", "log_change", "equity_term", "cost_term")


def _unavailable(status):
    return dict(status=status, **dict.fromkeys(FIELDS)), None


def _stock_move(row, needed):
    returns = row.get("r")
    if returns is None:
        return None if needed else ZERO
    move = ZERO
    for value, change in zip(row["x"], returns, strict=True):
        if not needed or not value:
            continue
        if change is None:
            return None
        if not isfinite(change) or change < -1:
            raise ValueError("Недопустимый исход удерживаемой бумаги")
        move += value * Fraction(str(change))
    return move


def _log_change_and_weight(old, new):
    delta = new - old
    if not delta:
        return 0.0, 1 / float(old)
    relative = float(delta / old)
    if relative <= -0.5:
        gap = log(float(new)) - log(float(old))
        return gap, gap / float(delta)
    gap = log1p(relative)
    return gap, (gap / relative if relative else 1.0) / float(old)


def _evaluate(row):
    guard = row["guard"]
    status, plan = guard["status"], guard["plan"]
    if status == "STOP":
        if plan is not None:
            raise ValueError("У STOP появился план")
        return _unavailable("STOP")
    if status not in ("FULL", "CUT") or plan is None:
        raise ValueError("Допуск защиты")
    raw = row["raw"]
    if any(p["A"] != 1 - p["cost"] for p in (raw, plan)):
        raise ValueError("Капитал после расходов")

    move = _stock_move(row, bool(raw["stock"] or plan["stock"]))
    observed = row.get("g")
    if move is None or observed is None:
        return _unavailable("UNKNOWN")
    base = raw["A"] + raw["scale"] * move
    factor = plan["A"] + plan["scale"] * move
    if min(base, factor) <= 0 or not isfinite(observed) or observed <= 0:
        raise ValueError("Неположительный или неконечный множитель")
    if abs(float(base) - observed) > TOL:
        raise ValueError("Сверка исходного закрытия")

    log_change, weight = _log_change_and_weight(base, factor)
    equity_term = weight * float((plan["scale"] - raw["scale"]) * move)
    cost_term = weight * float(raw["cost"] - plan["cost"])
    if abs(fsum((equity_term, cost_term)) - log_change) > TOL:
        raise ValueError("Сверка разложения")
    return dict(status=status, factor=factor, log_change=log_change,
                equity_term=equity_term, cost_term=cost_term), base


def evaluate(row):
    """Множитель защиты и вклады в разность лог-роста с исходным планом"""
    return _evaluate(row)[0]
