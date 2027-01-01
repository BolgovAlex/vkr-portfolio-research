"""Локальный результат выбора в паре BH"""

from itertools import product
from math import fsum, isclose, isfinite

import numpy as np

from r173 import feed


BLOCK = 12
SCALE = 10_000


class MissingOutcome(ValueError):
    """Отсутствует обязательная оценка пары"""


def _interval(values):
    if not feed.exposed(values):
        return None
    try:
        stats = feed.interval(values, BLOCK)
    except ValueError as error:
        if error.args == ("Нет опоры для интервала",):
            return None
        raise
    return stats if min(stats["support"]) >= 5 else None


def _verdict(stats):
    if any(item is None for item in stats.values()):
        return "UNKNOWN"
    if all(item["mean"] >= feed.DELTA and item["low"] > 0 for item in stats.values()):
        return "PASS"
    return "UNCONFIRMED"


def _vector(values):
    return np.array([0.0 if value is None else value for value in values])


def _interval_vectors(values, stats):
    """Вклады календарных месяцев в среднее и две границы в общем масштабе"""
    series = _vector(values)
    mask = np.array([value is not None for value in values])
    indices = feed.block_indices(len(series), BLOCK)
    sizes = mask[indices].sum(axis=1)
    means = series[indices].sum(axis=1) / sizes
    order = np.argsort(means, kind="stable")
    result = [series]
    for key, p in (("low", 0.025), ("high", 0.975)):
        position = (len(order) - 1) * p
        i = int(position)
        fraction = position - i
        weights = np.zeros(len(series))
        for index, share in ((order[i], 1 - fraction), (order[i + 1], fraction)):
            counts = np.bincount(indices[index], minlength=len(series))
            weights += share * counts * (stats["n"] / sizes[index])
        contributions = series * weights
        feed.require(
            isclose(fsum(contributions) / stats["n"], stats[key], rel_tol=1e-12, abs_tol=1e-14),
            "Сверка границы",
        )
        result.append(contributions)
    return result


def _safe_to_add(published, candidate):
    """Защита прямых и восстанавливаемых знаковых сумм перед округлением"""
    combined = np.array([*published, *candidate])
    signs = [
        weights for weights in product((0, -1, 1), repeat=len(combined))
        if any(weights[len(published):]) and next(value for value in weights if value) == 1
    ]
    differences = np.array(signs) @ combined
    support = np.count_nonzero(np.abs(differences) > feed.EPS, axis=1)
    # Тождественно нулевой ряд не раскрывает ненулевой вклад
    return bool(np.all((support >= 5) | np.all(differences == 0, axis=1)))


def _publish(net, gross, stats):
    summary = {key: {"net": None, "gross": None} for key in feed.DECISIONS}
    published = []
    for key in feed.DECISIONS:
        if stats[key] is not None:
            candidate = _interval_vectors(net[key], stats[key])
            if _safe_to_add(published, candidate):
                summary[key]["net"] = feed.estimate(net[key], BLOCK, SCALE)
                published.extend(candidate)
    for key in feed.DECISIONS:
        if feed.exposed(gross[key]):
            candidate = [_vector(gross[key])]
            if _safe_to_add(published, candidate):
                summary[key]["gross"] = feed.aggregate(gross[key], SCALE)
                published.extend(candidate)
    return summary


def actions(rows):
    rows = tuple(rows)
    feed.require(
        len(rows) == 270 and len({row["day"][:7] for row in rows}) == 270,
        "Календарь",
    )
    result = feed.counts(rows)
    net = {key: [None] * len(rows) for key in feed.DECISIONS}
    gross = {key: [None] * len(rows) for key in feed.DECISIONS}
    counts = {key: {"switches": 0, "to_b": 0, "to_h": 0} for key in feed.DECISIONS}

    for i, row in enumerate(rows):
        if row["fit"] is None:
            continue
        choices = row["choices"]
        feed.require(
            row["ready"] and choices["H"] == "H"
            and all(choices[key] in ("B", "H") for key in ("CAL_HB", "CAL_H")),
            "Выбор состава",
        )
        directions = {key: feed.sign(choices, key) for key in feed.DECISIONS}
        pair = row["pair"]
        values, after = pair.get("g"), pair.get("d")
        if values is None or after is None or any(value is None for value in values):
            raise MissingOutcome("Закрытие пары")
        left, right = values
        fee = pair["fee"]
        feed.require(
            isfinite(after) and fee >= feed.ZERO and after == feed.previous.spread(left, right),
            "Оценка пары",
        )
        before = feed.previous.spread(left + fee, right + fee)
        for key, direction in directions.items():
            counts[key]["to_b"] += int(direction == 1)
            counts[key]["to_h"] += int(direction == -1)
            counts[key]["switches"] += abs(direction)
            net[key][i] = direction * after
            gross[key][i] = direction * before

    stats = {key: _interval(net[key]) for key in feed.DECISIONS}
    summaries = _publish(net, gross, stats)
    result["controls"] = {key: counts[key] | summaries[key] for key in feed.DECISIONS}
    result["verdict"] = _verdict(stats)
    return result
