"""Реализованные разности V минус E на общем календаре"""

from math import fsum, isclose
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r153 import feed


def panel(rows):
    active = np.array([r["ready"] for r in rows], dtype=bool)
    feed.require(active.any(), "Нет активных месяцев")
    y = np.array([(r["y"]["V"], r["y"]["E"]) if r["ready"] else (0.0, 0.0) for r in rows])
    losses = np.array([(feed.loss(v), feed.loss(e)) for v, e in y])
    return active, y, losses


def variance_terms(y, active):
    mu = y[active].mean(axis=0)
    square = (y - mu) ** 2
    return np.where(active, square[:, 0] - square[:, 1], 0.0)


def bootstrap_center(values, indices, active, counts):
    draws = values[indices]
    center = np.where(active, draws, 0.0).sum(axis=1) / counts
    variance = np.where(active, (draws - center[:, None]) ** 2, 0.0).sum(axis=1) / counts
    return center, variance


def endpoints(draws, indices, counts, terms):
    """Вклады месяцев в границы, включая оба члена интерполяции"""
    order = np.argsort(draws, kind="stable")
    vectors, support = [], []
    for percentile in (0.025, 0.975):
        rank = percentile * (len(order) - 1)
        ratio = rank - int(rank)
        vector = np.zeros(indices.shape[1])
        relevant = np.zeros(indices.shape[1], dtype=bool)
        for offset, weight in ((0, 1 - ratio), (1, ratio)):
            if weight == 0:
                continue
            i = order[int(rank) + offset]
            freq = np.bincount(indices[i], minlength=len(vector))
            values = terms(i)
            relevant |= (freq > 0) & (np.abs(values) > feed.EPS)
            vector += weight * freq * values / counts[i]
        vectors.append(vector)
        support.append(int(relevant.sum()))
    return vectors, support


def block_result(active, y, losses, block):
    n = int(active.sum())
    loss_delta = losses[:, 0] - losses[:, 1]
    observed = [value if ready else None for value, ready in zip(loss_delta, active, strict=True)]
    loss = feed.interval(observed, block=block)
    indices = feed.block_indices(len(active), block)
    mask = active[indices]
    counts = mask.sum(axis=1)
    feed.require(counts.min() > 0, "Нет активных месяцев в повторе")
    loss_draws = loss_delta[indices].sum(axis=1) / counts
    loss_points, loss_support = endpoints(loss_draws, indices, counts, lambda _: loss_delta)

    center_v, var_v = bootstrap_center(y[:, 0], indices, mask, counts)
    center_e, var_e = bootstrap_center(y[:, 1], indices, mask, counts)
    var_draws = var_v - var_e

    def centered_delta(i):
        return np.where(active, (y[:, 0] - center_v[i]) ** 2 - (y[:, 1] - center_e[i]) ** 2, 0.0)

    var_points, var_support = endpoints(var_draws, indices, counts, centered_delta)
    var_obs = variance_terms(y, active)
    low, high = map(float, np.quantile(var_draws, (0.025, 0.975), method="linear"))
    variance = dict(
        mean=fsum(var_obs) / n, low=low, high=high,
        support=(int(np.count_nonzero(np.abs(var_obs) > feed.EPS)), *var_support),
    )
    feed.require(
        loss["n"] == n and tuple(loss_support) == loss["support"][1:]
        and all(isclose(fsum(points[i]), result[key], rel_tol=1e-10, abs_tol=1e-13)
                for points, result in ((loss_points, loss), (var_points, variance))
                for i, key in enumerate(("low", "high"))),
        "Вклады в линейные процентили",
    )
    return dict(loss=loss, variance=variance, loss_points=loss_points, variance_points=var_points)


def realized(rows):
    result = block_result(*panel(rows), block=6)
    loss, variance = result["loss"], result["variance"]
    return dict(
        n=loss["n"], mean=loss["mean"], low=loss["low"], high=loss["high"],
        variance=variance["mean"], var_low=variance["low"], var_high=variance["high"],
    )
