"""Контрасты уже выбранных действий на сохраненных входах M"""

from math import fsum, isfinite, log
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r143.results.sol_1.api import block_indices, bounds


CONTROLS = ("by_H", "H", "B", "M", "by_B", "by_fee")
FORECAST = {"by_H": "H", "by_B": "B", "by_fee": "fee"}


def prepare(rows):
    if not rows:
        raise ValueError("Нет месячных переходов")
    samples = []
    for row in rows:
        choices = row["choice"]
        g = row["g"]
        if any(choices[name] not in ("H", "B") for name in ("mix", "H", "B", "fee")):
            raise ValueError("Неизвестное сохраненное действие")
        if any(not isfinite(g[name]) or g[name] <= 0 for name in ("H", "B", "M")):
            raise ValueError("Неположительный или неизвестный множитель")
        samples.append((choices, {a: log(g[a]) for a in ("H", "B", "M")}))
    return tuple(samples)


def action(choices, control):
    return choices[FORECAST[control]] if control in FORECAST else control


def contrast(samples, control):
    return tuple(g[choices["mix"]] - g[action(choices, control)] for choices, g in samples)


def switches(samples):
    plus, minus = [], []
    for choices, g in samples:
        gap = g["B"] - g["H"]
        plus.append(gap if (choices["mix"], choices["H"]) == ("B", "H") else 0.0)
        minus.append(-gap if (choices["mix"], choices["H"]) == ("H", "B") else 0.0)
    return tuple(plus), tuple(minus)


def estimate(rows, control):
    """Парный интервал по основному блоку в шесть месяцев"""
    if control not in CONTROLS[:4]:
        raise ValueError("Контроль вне интерфейса")
    samples = prepare(rows)
    series = contrast(samples, control)
    n = len(series)
    (low, high), _ = bounds(series, block_indices(n, 6))
    plus = minus = None
    if control == "by_H":
        to_b, to_h = switches(samples)
        plus, minus = fsum(to_b) / n, fsum(to_h) / n
    return dict(mean=fsum(series) / n, low=low, high=high, plus=plus, minus=minus)
