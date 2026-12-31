"""Денежный эффект готовых структур V и E на одном входящем счете"""

from math import fsum, isfinite, log, log1p
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r153 import feed


def _transition(row):
    y_v, y_e = (row["y"][k] for k in feed.SIZES)
    a_v, a_e = (row["points"][k]["A"] for k in feed.SIZES)
    if any(not isfinite(y) or y <= -1 for y in (y_v, y_e)):
        raise ValueError("Недопустимый прирост портфеля")
    if any(not isfinite(a) or not 0 < a <= 1 for a in (a_v, a_e)):
        raise ValueError("Недопустимый остаток капитала")
    if not row["ready"] and (y_v != 0 or y_e != 0 or a_v != a_e):
        raise ValueError("Разные денежные выходы")

    loss_v, loss_e = feed.loss(y_v), feed.loss(y_e)
    log_cost_v, log_cost_e = log(a_v), log(a_e)
    log_v, log_e = log_cost_v + log1p(y_v), log_cost_e + log1p(y_e)
    simple, correction, cost = y_v - y_e, loss_e - loss_v, log_cost_v - log_cost_e
    net = fsum((simple, correction, cost))
    if abs(net - (log_v - log_e)) > feed.EPS:
        raise ValueError("Сверка разложения роста")

    downside_v = max(0.0, 1 - a_v * (1 + y_v))
    downside_e = max(0.0, 1 - a_e * (1 + y_e))
    return dict(
        net=net, simple=simple, correction=correction, cost=cost,
        log_v=log_v, log_e=log_e, loss_v=loss_v, loss_e=loss_e,
        downside=downside_v - downside_e, downside_v=downside_v, downside_e=downside_e,
    )


def growth(rows):
    """Точные средние V минус E и парный интервал лог-роста для блока 6"""
    months = tuple(map(_transition, rows))
    interval = feed.interval(tuple(row["net"] for row in months), block=6)
    return {
        **{key: interval[key] for key in ("mean", "low", "high")},
        **{key: fsum(row[key] for row in months) / len(months)
           for key in ("simple", "correction", "cost", "downside")},
    }
