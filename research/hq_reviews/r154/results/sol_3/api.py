"""Денежная доступность и возможность перераспределить покупки по сигналу"""

from math import fsum
from typing import NamedTuple


EPS = 1e-10


class Month(NamedTuple):
    full: bool
    choice: bool
    changed: bool
    equity: float
    uncovered: float


def required_proceeds(cash, total, a, net_sales):
    """Точный порог модели без EPS. None - дефицит при нулевой выручке"""
    deficit = (1 + a) * total - cash
    if deficit <= 0:
        return 0.0
    return deficit / net_sales if net_sales > 0 else None


def measure(row):
    budget = row["budget"]
    uncovered = max(0.0, row["total"] - budget)
    full = uncovered <= EPS
    choice = not full and budget > EPS and sum(d > EPS for d in row["caps"]) >= 2
    changed = any(
        abs(h - b) > EPS for h, b in zip(row["p"]["H"], row["p"]["B"], strict=True)
    )
    equity = fsum(row["x"]["U"]) / row["A"]
    return Month(full, choice, changed, equity, uncovered)


def aggregate(months):
    n = len(months)
    full = sum(m.full for m in months)
    return {
        "full": full,
        "limited": n - full,
        "choice": sum(m.choice for m in months),
        "changed": sum(m.changed for m in months),
        "equity": fsum(m.equity for m in months) / n if n else None,
    }


def funding(rows):
    """Сводка по активным месяцам для одного уровня доступности выручки"""
    return aggregate(tuple(measure(row) for row in rows if row["ready"]))
