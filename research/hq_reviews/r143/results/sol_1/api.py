"""Парные месячные контрасты и круговой блочный интервал"""

from math import fsum, isfinite, log

import numpy as np


PAIRS = (("hist", "equal"), ("hist", "base"), ("equal", "base"),
         ("dust_hist", "dust_equal"), ("dust_hist", "base"), ("full", "base"))
REPEATS = 10000
SEED = 1729


def log_returns(rows, arms):
    results = {arm: [] for arm in arms}
    for row in rows:
        for arm in arms:
            multiplier = row["g"][arm]
            if not isfinite(multiplier) or multiplier <= 0:
                raise ValueError("Неположительный или неизвестный месячный множитель")
            results[arm].append(log(multiplier))
    if not rows:
        raise ValueError("Нет месячных переходов")
    return results


def contrast(logs, arm, control):
    return tuple(a - b for a, b in zip(logs[arm], logs[control], strict=True))


def block_indices(n, length):
    if n < 1 or length < 1:
        raise ValueError("Нет календарной поддержки")
    starts = np.random.default_rng(SEED).integers(0, n, size=(REPEATS, (n + length - 1) // length))
    return ((starts[:, :, None] + np.arange(length)) % n).reshape(REPEATS, -1)[:, :n]


def bounds(series, indices):
    """Интервал и опорные месяцы его границ для контроля раскрытия"""
    data = np.asarray(series, dtype=float)
    sample_means = np.mean(data[indices], axis=1)
    probabilities = (0.025, 0.975)
    interval = tuple(map(float, np.quantile(sample_means, probabilities, method="linear")))
    order = np.argsort(sample_means, kind="stable")
    evidence = []
    for q in probabilities:
        position = q * (len(order) - 1)
        i = int(position)
        fraction = position - i
        counts = np.bincount(indices[order[i]], minlength=len(data)) * (1 - fraction)
        if fraction:
            counts += fraction * np.bincount(indices[order[i + 1]], minlength=len(data))
        evidence.append(data * counts)
    return interval, evidence


def estimate(rows, arm, control):
    """Чистая оценка по основному блоку в шесть месяцев, в логарифмах"""
    if (arm, control) not in PAIRS:
        raise ValueError("Пара вне утвержденного сравнения")
    series = contrast(log_returns(rows, (arm, control)), arm, control)
    (low, high), _ = bounds(series, block_indices(len(series), 6))
    return dict(mean=fsum(series) / len(series), low=low, high=high)
