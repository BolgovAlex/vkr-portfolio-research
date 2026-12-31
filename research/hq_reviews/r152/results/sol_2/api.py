"""Эффект замены одной поправки для размера равновесной корзины"""

from math import fsum, isfinite, log, log1p
from pathlib import Path
import sys


_REVIEWS = str(Path(__file__).resolve().parents[3])
if _REVIEWS not in sys.path:
    sys.path.insert(0, _REVIEWS)

from r152 import feed


CONTROLS = ("H", "E", "HALF")
METRICS = ("total", "exposure", "cost")


def _logs(points, changes):
    capital = {size: points[size]["A"] for size in feed.SIZES}
    if any(not isfinite(a) or not 0 < a <= 1 for a in capital.values()):
        raise ValueError("Капитал после расходов")
    if any(not isfinite(changes[k]) or changes[k] <= -1 for k in feed.SIZES):
        raise ValueError("Неположительный множитель закрытия")
    stocks = {k: log1p(changes[k]) for k in feed.SIZES}
    costs = {k: log(capital[k]) for k in feed.SIZES}
    return capital, stocks, costs


def _effect(left, right, stocks, costs):
    if left == right:
        return dict(total=0.0, exposure=0.0, cost=0.0, switched=False)
    exposure = stocks[left] - stocks[right]
    cost = costs[left] - costs[right]
    return dict(total=fsum((exposure, cost)), exposure=exposure, cost=cost, switched=True)


def _monthly(row):
    points, choice, changes = row["points"], row["choice"], row["y"]
    capital, stocks, costs = _logs(points, changes)
    if any(choice[k] not in feed.SIZES for k in feed.LAWS):
        raise ValueError("Выбранный размер")
    if abs(changes["E"] - 2 * changes["HALF"]) > feed.EPS:
        raise ValueError("Размеры одной корзины")
    ready = row["ready"]
    if not ready and (
        any(choice[k] != "HALF" for k in feed.LAWS)
        or any(changes[k] != 0 for k in feed.SIZES)
        or capital["E"] != capital["HALF"]
    ):
        raise ValueError("Денежный месяц")

    figures = {}
    for control in CONTROLS:
        left, right = choice["B"], choice["H"] if control == "H" else control
        if not ready:
            right = left
        item = _effect(left, right, stocks, costs)
        lhs = capital[left] * (1 + changes[left])
        rhs = capital[right] * (1 + changes[right])
        if abs(log(lhs / rhs) - item["total"]) > feed.EPS:
            raise ValueError("Сверка чистого множителя")
        figures[control] = item
    return figures


def growth(rows):
    """Парный результат B минус H в натуральных логарифмах"""
    values = [_monthly(row)["H"] for row in rows]
    main = feed.interval(tuple(row["total"] for row in values), block=6)
    return dict(
        **{key: main[key] for key in ("mean", "low", "high")},
        switches=sum(row["switched"] for row in values),
        exposure=fsum(row["exposure"] for row in values) / len(values),
        cost=fsum(row["cost"] for row in values) / len(values),
    )
