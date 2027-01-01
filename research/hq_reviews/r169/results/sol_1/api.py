"""Точные границы масштаба для неизменной цели и пяти оценок риска"""

from collections import defaultdict
from math import floor
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r169 import feed


def _fee_lines(x, c, e):
    """Продлить каждый линейный участок комиссии на весь интервал [0, 1]"""
    intercept = feed.F * (e + sum(c, feed.ZERO))
    slope = feed.ZERO
    jumps = defaultdict(lambda: feed.ZERO)
    for target, old in zip(x, c, strict=True):
        rate = feed.F * target
        slope += -rate if old > 0 else rate
        if 0 < old < target:
            jumps[old / target] += 2 * rate
    yield intercept, slope
    for point, jump in sorted(jumps.items()):
        intercept -= point * jump
        slope += jump
        yield intercept, slope


def _upper(lines, direction, budget):
    """Пересечь полупрямые для всех опорных линий при допустимом нуле"""
    top = feed.ONE
    for intercept, slope in lines:
        slope += direction
        if slope > 0:
            top = min(top, (budget - intercept) / slope)
    return top


def _continuous(book):
    x, c, e = (book[key] for key in ("x", "c", "e"))
    lines = tuple(_fee_lines(x, c, e))
    fee_at_zero = lines[0][0]
    feed.require(fee_at_zero <= feed.BUDGET, "Нет допуска даже в деньгах")

    # При ненулевой цели лимит акций обеспечивает положительную стоимость и кассу
    exposure = max(10 * max(x, default=feed.ZERO), 5 * sum(x, feed.ZERO) / 4)
    common = _upper(lines, exposure, feed.ONE)
    edges = {
        arm: min(common, _upper(lines, book["risk"][arm], feed.BUDGET))
        for arm in feed.ARMS
    }
    feed.require(
        edges["MAX"] == min(edges["H"], edges["B"])
        and edges["ROBUST"] <= min(edges["MAX"], edges["MIX"]),
        "Вложенность непрерывных допусков",
    )
    return common, edges


def _check_neighbors(book, common, steps):
    """Сверить общую кассовую границу и границы риска с денежным расчетом"""
    plans = {}

    def plan(k):
        if k not in plans:
            plans[k] = feed.trade(book, k)
        return plans[k]

    k_common = floor(common * feed.GRID)
    feed.require(
        plan(k_common)["allowed"]
        and (k_common == feed.GRID or not plan(k_common + 1)["allowed"]),
        "Граница обязательных ограничений",
    )
    for arm, k in steps.items():
        risk = book["risk"][arm]
        feed.require(
            feed.fits(plan(k), risk)
            and (k == feed.GRID or not feed.fits(plan(k + 1), risk)),
            "Граница допустимой ступени",
        )
    feed.require(steps == book["k"], "Несовпадение с заданной сеткой")


def frontiers(rows):
    """Свести непрерывные границы и ступени без публикации отдельных сигналов"""
    result = {
        name: dict(
            active=0, gap=0, cut=0, mix_cut=0, continuous_cut=0,
            false_steps=0, full=dict.fromkeys(feed.ARMS, 0), common_cap=0,
        )
        for name in feed.BOOKS
    }
    for row in rows:
        if not row["ready"]:
            continue
        for name, counts in result.items():
            book = row["books"][name]
            common, edges = _continuous(book)
            steps = {arm: floor(value * feed.GRID) for arm, value in edges.items()}
            _check_neighbors(book, common, steps)
            counts["active"] += 1
            counts["gap"] += book["risk"]["ROBUST"] > book["risk"]["MAX"]
            counts["continuous_cut"] += edges["ROBUST"] < edges["MAX"]
            removed = steps["MAX"] - steps["ROBUST"]
            counts["cut"] += removed > 0
            counts["mix_cut"] += steps["ROBUST"] < steps["MIX"]
            counts["false_steps"] += removed
            counts["common_cap"] += common < feed.ONE
            for arm, k in steps.items():
                counts["full"][arm] += k == feed.GRID
    return result
