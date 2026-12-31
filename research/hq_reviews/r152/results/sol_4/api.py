"""Размер равновесной корзины при разных расходах перехода"""

from math import fsum, log, log1p
from typing import NamedTuple


BASE = (10, 0)
GRID = ((0, 0), (3, 0), (5, 0), BASE, (25, 0), (50, 0), (10, 1), (10, 10), (10, 100))


class Decision(NamedTuple):
    choices: tuple[str, str]
    buys: tuple[float, float]
    cost_gap: float

    @property
    def direction(self):
        h, b = self.choices
        return int(b == "E") - int(h == "E")


def _decision(points, choice):
    h, b = (choice[law] for law in ("H", "B"))
    return Decision(
        (h, b),
        (points[h]["buys"], points[b]["buys"]),
        log(points["E"]["A"]) - log(points["HALF"]["A"]),
    )


def _decisions(feed, row, rates):
    signal = {k: row[k] for k in ("c", "e", "w", "stats", "ready")}
    original = _decision(row["points"], row["choice"])
    repriced = {rate: _decision(*feed.action(signal, *rate)) for rate in rates}
    if BASE in repriced:
        feed.require(repriced[BASE] == original, "Исходное решение")
    return original, repriced


def friction(rows, fee_bp, slip_bp):
    """Парные разности натурального логарифма по всем переходам"""
    from r152 import feed

    if not rows:
        raise ValueError("Нет месячных переходов")

    rate = (fee_bp, slip_bp)
    changed = []
    fixed = []
    switches = 0
    for row in rows:
        original, repriced = _decisions(feed, row, (rate,))
        trial = repriced[rate]
        move = log1p(row["y"]["E"]) - log1p(row["y"]["HALF"])
        switches += trial.direction != 0
        payoff = move + trial.cost_gap
        changed.append(trial.direction * payoff)
        fixed.append(original.direction * payoff)
    return dict(switches=switches, mean=fsum(changed) / len(rows), fixed=fsum(fixed) / len(rows))
