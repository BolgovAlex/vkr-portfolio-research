"""Оборот и совместные превышения потери и просадки"""

from collections import Counter
from math import fsum, isfinite


YEAR = 12
LIMIT = 0.25
CELLS = ("both", "loss_only", "drawdown_only", "neither")


def path(g):
    """Множитель к входу и наибольшее снижение от текущего пика"""
    value = peak = 1.0
    drawdown = 0.0
    for factor in g:
        value *= factor
        if not isfinite(value) or value <= 0:
            raise ValueError("Не определена положительная стоимость счета")
        peak = max(peak, value)
        drawdown = max(drawdown, 1 - value / peak)
    return value, drawdown


def limits(b):
    """Полный срок и все двенадцатимесячные окна по одной книге"""
    g, turnover, losses = b["g"], b["turnover"], b["loss"]
    if not (len(g) >= YEAR and len(g) == len(turnover) and len(losses) == len(g) - YEAR + 1):
        raise ValueError("Неполная месячная или годовая цепочка")
    if any(not isfinite(x) or x <= 0 for x in g):
        raise ValueError("Неположительный или неизвестный месячный множитель")
    if any(not isfinite(t) or t < 0 for t in turnover):
        raise ValueError("Отрицательный или неизвестный номинал оборота")

    _, mdd = path(g)
    counts = Counter(dict.fromkeys(CELLS, 0))
    for i, loss in enumerate(losses):
        end, drawdown = path(g[i:i + YEAR])
        if loss != 1 - end or drawdown < loss:
            raise ValueError("Годовые потери расходятся с цепочкой множителей")
        if drawdown > LIMIT:
            counts["both" if loss > LIMIT else "drawdown_only"] += 1
        else:
            counts["loss_only" if loss > LIMIT else "neither"] += 1
    return dict(mdd=mdd, turnover=YEAR * fsum(turnover) / len(g), **counts)
