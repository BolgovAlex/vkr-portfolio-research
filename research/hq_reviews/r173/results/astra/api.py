"""Вклад остаточного прогноза B в точность калибровки на паре BH"""

import sys
from math import fsum, isfinite, ulp
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r173 import feed


def _terms(y, fit):
    if y is None or not isfinite(y):
        raise ValueError("UNKNOWN")
    pred = fit["pred"]
    e = y - pred["CAL_H"]
    after = y - pred["CAL_HB"]
    z = pred["CAL_HB"] - pred["CAL_H"]
    feed.require(fit["used_b"] or z == 0, "Поправка без признака")
    cross = 2 * e * z
    penalty = z * z
    gain = e**2 - after**2
    # При близких квадратах масштаб погрешности задают сами слагаемые
    scale = max(e * e, after * after, abs(cross), penalty)
    feed.require(
        isfinite(scale) and abs(fsum((cross, -penalty, -gain))) <= 32 * ulp(scale),
        "Разложение",
    )
    return (cross, penalty, gain), abs(after) < abs(e), abs(after) > abs(e)


def _public(columns, neighbors):
    """Связанная тройка скрывается, если вычитание раскрывает редкий вклад"""
    checked = list(neighbors)
    for series in columns.values():
        if not feed.exposed(series):
            return dict.fromkeys(columns)
        for other in checked:
            diff = [
                None if x is None else x - y
                for x, y in zip(series, other, strict=True)
            ]
            if not feed.exposed(diff):
                return dict.fromkeys(columns)
        checked.append(series)
    return {k: feed.aggregate(v, 10**8) for k, v in columns.items()}


def decompose(rows):
    counts = feed.counts(rows)
    feed.require(len({r["day"] for r in rows}) == len(rows), "Повтор месяца")
    columns: dict[str, list[float | None]] = {
        k: [None] * len(rows) for k in ("cross", "penalty", "gain")
    }
    # Общие сводки ошибок нужны только для проверки опоры разностей
    squares: dict[str, list[float | None]] = {k: [None] * len(rows) for k in feed.MODELS}
    against_mean: list[float | None] = [None] * len(rows)
    extra = improved = worse = 0
    for i, row in enumerate(rows):
        fit = row["fit"]
        if fit is None:
            continue
        y = row["pair"]["d"]
        values, better, poorer = _terms(y, fit)
        for series, value in zip(columns.values(), values, strict=True):
            series[i] = value
        extra += int(fit["used_b"])
        improved += better
        worse += poorer
        losses = {k: (y - fit["pred"][k]) ** 2 for k in feed.MODELS}
        for model, loss in losses.items():
            squares[model][i] = loss
        against_mean[i] = losses["MEAN"] - losses["CAL_HB"]
    return {
        **counts,
        **_public(columns, [*squares.values(), against_mean]),
        "extra_active": extra,
        "improved": improved,
        "worse": worse,
    }
