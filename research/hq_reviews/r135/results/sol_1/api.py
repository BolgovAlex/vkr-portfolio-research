"""Ранговый Ridge на зрелых сечениях с равным весом дат"""

from dataclasses import dataclass

import numpy as np


FEATURES = 6
PENALTY = 1.0


class Invalid(ValueError):
    """Код причины остановки, пригодный для публикации"""


@dataclass(frozen=True)
class Model:
    slope: np.ndarray
    intercept: float
    months: int
    observations: int


def finite_vector(data, ndim, reason):
    try:
        if np.iscomplexobj(data):
            raise Invalid(reason)
        values = np.asarray(data, dtype=np.float64)
    except (ValueError, TypeError, OverflowError) as exc:
        raise Invalid(reason) from exc
    if values.ndim != ndim or not len(values) or not np.isfinite(values).all():
        raise Invalid(reason)
    return values


def fit(train, day):
    """Решить центрированную задачу, сохраняя вес каждого месяца"""
    xs, ys, weights = [], [], []
    previous_end = None
    for block in train:
        start, end = block["day"], block["end"]
        if not (
            isinstance(start, str) and isinstance(end, str) and start < end < day
            and (previous_end is None or previous_end < end)
        ):
            raise Invalid("IMMATURE_OR_UNORDERED_TRAIN")
        x = finite_vector(block["X"], 2, "TRAIN_FEATURES")
        y = finite_vector(block["y"], 1, "TRAIN_TARGETS")
        if x.shape != (len(y), FEATURES):
            raise Invalid("TRAIN_SHAPE")
        xs.append(x)
        ys.append(y)
        weights.append(np.full(len(y), 1 / len(y)))
        previous_end = end

    if not weights:
        raise Invalid("NO_MATURE_TRAIN")
    values, outcomes, w = np.vstack(xs), np.concatenate(ys), np.concatenate(weights)
    try:
        with np.errstate(over="raise", invalid="raise"):
            mean_x = (w @ values) / w.sum()
            mean_y = (w @ outcomes) / w.sum()
            constant_columns = np.all(values == values[0], axis=0)
            mean_x[constant_columns] = values[0, constant_columns]
            if np.all(outcomes == outcomes[0]):
                mean_y = outcomes[0]
            centered = values - mean_x
            weighted_transpose = centered.T * w
            gram = weighted_transpose @ centered + PENALTY * np.eye(FEATURES)
            rhs = weighted_transpose @ (outcomes - mean_y)
            slope = np.linalg.solve(gram, rhs)
            intercept = float(mean_y - mean_x @ slope)
    except (FloatingPointError, np.linalg.LinAlgError) as exc:
        raise Invalid("RIDGE_ARITHMETIC") from exc
    if not np.isfinite(slope).all() or not np.isfinite(intercept):
        raise Invalid("RIDGE_NONFINITE")
    return Model(slope, intercept, len(xs), len(outcomes))


def estimate(s):
    """Один и тот же расчет для общего вызова и авторской диагностики коэффициентов"""
    if not s["rank_ok"]:
        return {}, None
    model = fit(s["train"], s["day"])
    current = finite_vector(s["features"], 2, "SIGNAL_FEATURES")
    if current.shape[1] != FEATURES:
        raise Invalid("SIGNAL_SHAPE")
    try:
        with np.errstate(over="raise", invalid="raise"):
            scores = current @ model.slope + model.intercept
    except FloatingPointError as exc:
        raise Invalid("SCORE_ARITHMETIC") from exc
    if not np.isfinite(scores).all():
        raise Invalid("SCORE_NONFINITE")
    return {"ridge": scores}, model


def predict(s):
    """Интерфейс штаба, использует только признаки и зрелые обучающие записи"""
    scores, _ = estimate(s)
    return scores
