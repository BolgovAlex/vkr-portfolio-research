"""Точность готовых прогнозов и защита парных календарных оценок"""

from itertools import combinations
from math import isclose, isfinite
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r173 import feed


BLOCKS = (6, 12, 24)
MONTHS = 270
SCALE = 10**8
MAIN = "CAL_HB"


def _errors(rows):
    errors = {model: [] for model in feed.MODELS}
    for row in rows:
        fit = row["fit"]
        if fit is None:
            for series in errors.values():
                series.append(None)
            continue
        fact = row["pair"]["d"]
        feed.require(fact is not None, "UNKNOWN - пропущен исход")
        for model, series in errors.items():
            value = (fact - fit["pred"][model]) ** 2
            feed.require(isfinite(value), "Квадрат ошибки")
            series.append(value)
    return errors


def _endpoints(values, indices, counts, evaluated):
    """Вклады месяцев в процентили при общем знаменателе evaluated"""
    x = np.asarray([0.0 if v is None else v for v in values], dtype=float)
    means = x[indices].sum(axis=1) / counts
    order = np.argsort(means, kind="stable")
    for probability in (0.025, 0.975):
        position = (len(order) - 1) * probability
        low = int(position)
        fraction = position - low
        first, second = order[low], order[low + 1]
        weights = (1 - fraction) * np.bincount(indices[first], minlength=MONTHS) / counts[first]
        weights += fraction * np.bincount(indices[second], minlength=MONTHS) / counts[second]
        yield x * (evaluated * weights)


def _gain(errors, control, draws, evaluated):
    values = tuple(
        None if base is None else base - trial
        for base, trial in zip(errors[control], errors[MAIN], strict=True)
    )
    blocks = {}
    evidence = {}
    enough = feed.exposed(values)
    raw_main = None
    for block, (indices, counts) in draws.items():
        key = str(block)
        blocks[key] = None
        if not enough or counts.min() == 0:
            continue
        estimate = feed.estimate(values, block, SCALE)
        if estimate is None:
            continue
        low, high = _endpoints(values, indices, counts, evaluated)
        for vector, boundary in ((low, "low"), (high, "high")):
            feed.require(
                isclose(float(vector.sum()) * SCALE / evaluated, estimate[boundary],
                        rel_tol=0, abs_tol=0.00000051),
                "Сверка вкладов в интервал",
            )
        if not (feed.exposed(low) and feed.exposed(high)):
            continue
        blocks[key] = estimate
        evidence[control, key + ".low"] = low
        evidence[control, key + ".high"] = high
        if block == 12:
            raw_main = feed.interval(values, block)
    if any(block is not None for block in blocks.values()):
        evidence[control, "gain"] = np.asarray([0.0 if v is None else v for v in values])
    return blocks, evidence, raw_main


def _rare_differences(terms):
    hidden = set()
    for (a, left), (b, right) in combinations(terms.items(), 2):
        if not feed.exposed(left - right):
            hidden.update((a, b))
    return hidden


def _prior_guard(rows, mse):
    """Проверить опору остатка при вычитании из открытых сводок RAW по R172"""
    warm = [row["pair"] for row in rows if row["ready"] and row["fit"] is None]
    if not warm:
        return
    h, b = (
        [(pair["d"] - pair["pred"][law]) ** 2 for pair in warm] for law in ("H", "B")
    )
    for model, values in (("RAW_H", h), ("RAW_B", b)):
        if not feed.exposed(values):
            mse[model] = None
    if not feed.exposed([right - left for left, right in zip(h, b, strict=True)]):
        mse["RAW_H"] = mse["RAW_B"] = None


def _suppress(mse, gains, hidden):
    for model, field in hidden:
        if field == "mse":
            mse[model] = None
        elif field == "gain":
            gains[model] = dict.fromkeys(gains[model])
        else:
            gains[model][field.split(".", 1)[0]] = None

    # Средняя прибавка восстанавливается из двух MSE, и наоборот
    while True:
        before = mse.copy()
        for control in feed.CONTROLS:
            gain_visible = any(block is not None for block in gains[control].values())
            if not gain_visible and mse[MAIN] is not None:
                mse[control] = None
            if gain_visible and (mse[control] is None) != (mse[MAIN] is None):
                mse[control] = mse[MAIN] = None
        if before == mse:
            return


def _verdict(gains, main):
    if any(gains[control]["12"] is None for control in feed.CONTROLS):
        return "UNKNOWN"
    return "PASS" if all(main[control]["low"] > 0 for control in feed.CONTROLS) else "UNCONFIRMED"


def accuracy(rows):
    """Вернуть сравнимые ошибки и интервалы только на строках с прогнозом"""
    rows = tuple(rows)
    feed.require(len(rows) == MONTHS, "Весь календарь")
    result = feed.counts(rows)
    errors = _errors(rows)
    mask = np.array([row["fit"] is not None for row in rows], dtype=bool)
    draws = {}
    for block in BLOCKS:
        indices = feed.block_indices(MONTHS, block)
        draws[block] = (indices, mask[indices].sum(axis=1))

    mse = {model: feed.aggregate(values, SCALE) for model, values in errors.items()}
    _prior_guard(rows, mse)
    terms = {
        (model, "mse"): np.asarray([0.0 if v is None else v for v in errors[model]])
        for model in feed.MODELS if mse[model] is not None
    }
    gains, raw = {}, {}
    for control in feed.CONTROLS:
        gains[control], evidence, raw[control] = _gain(errors, control, draws, result["evaluated"])
        terms.update(evidence)
    _suppress(mse, gains, _rare_differences(terms))
    return dict(result, mse=mse, gains=gains, verdict=_verdict(gains, raw))
