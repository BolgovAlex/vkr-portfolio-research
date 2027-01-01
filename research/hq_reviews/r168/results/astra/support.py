"""Защита средних, процентилей и восстанавливаемых разностей"""

from math import fsum
from typing import Any

import numpy as np

from r143.results.sol_1.api import block_indices
from r168 import feed

MINIMUM = 5


def _enough(values):
    return np.count_nonzero(np.abs(values) > feed.EPS) >= MINIMUM


def _admit(group, previous):
    """Сохраняем связанные величины вместе, не раскрывая малые остатки"""
    for j, v in enumerate(group):
        if not _enough(v) or any(not _enough(v - u) for u in previous + group[:j]):
            return False
    previous.extend(group)
    return True


def _bounds_by_month(values, length, stats):
    """Вклады исходных месяцев в границы для проверки разностей между оценками"""
    active = np.array([v is not None for v in values])
    x = np.array([0.0 if v is None else v for v in values])
    indices = block_indices(len(x), length)
    counts = active[indices].sum(axis=1)
    means = x[indices].sum(axis=1) / counts
    order = np.argsort(means, kind="stable")
    endpoints = []
    for p, key in ((0.025, "low"), (0.975, "high")):
        pos = (len(order) - 1) * p
        i = int(pos)
        fraction = pos - i
        weights = np.zeros(len(x))
        for j, share in ((i, 1 - fraction), (i + 1, fraction)):
            k = order[j]
            weights += share * np.bincount(indices[k], minlength=len(x)) / counts[k]
        # Приводим к тому же знаменателю, что и у исходной средней
        contributions = x[active] * weights[active] * stats["n"]
        feed.require(
            abs(fsum(contributions) / stats["n"] - stats[key]) <= feed.EPS,
            "STOP - вклады в процентиль",
        )
        endpoints.append(contributions)
    return endpoints


def _bp(x):
    return round(float(x) * 10000, 6)


def _decision(stats, supported):
    if not supported:
        return "UNKNOWN"
    if stats["mean"] > 0 and stats["low"] > 0:
        return "CANDIDATE"
    return "NOT_ESTABLISHED"


def publish(series, values):
    """Сначала основное сравнение, затем чувствительность и разложения"""
    previous = []
    gain = series["M"]["gain"]
    valid = _admit([gain], previous)
    mean = fsum(gain) / len(gain)
    visible = _bp(mean) if valid else None
    blocks = {}
    decision = "UNKNOWN"
    for length in (6, 3, 12):
        stats: dict[str, Any] = feed.interval(values, length)
        feed.require(
            stats["n"] == len(gain) and abs(stats["mean"] - mean) <= feed.EPS,
            "STOP - знаменатель или среднее",
        )
        ok = (valid and min(stats["support"]) >= MINIMUM
              and _admit(_bounds_by_month(values, length, stats), previous))
        blocks[str(length)] = dict(mean=visible,
                                   low=_bp(stats["low"]) if ok else None,
                                   high=_bp(stats["high"]) if ok else None)
        if length == 6:
            decision = _decision(stats, ok)

    books = {}
    for book in feed.BOOKS:
        columns = series[book]
        # Средняя M уже учтена один раз для всех длин блока
        group = [v for k, v in columns.items() if not (book == "M" and k == "gain")]
        group.append(columns["pure"] / 2)
        ok = (valid or book != "M") and _admit(group, previous)
        books[book] = {
            k: _bp(fsum(v) / len(v)) if ok else None for k, v in columns.items()
        }
        if book == "M":
            books[book]["gain"] = visible
    return books, blocks, decision
