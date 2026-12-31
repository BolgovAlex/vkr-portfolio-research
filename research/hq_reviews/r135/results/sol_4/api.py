"""Вероятности потери прямой связи для двух контролей R135"""

import numpy as np

from r134.results.sol_4.model import logistic, training_arrays

COLUMNS = {"vol_only": (1,), "age_vol": (0, 1)}


def predict(s):
    """На сигнале вернуть два вектора вероятности выхода для локальной оценки"""
    if not s["link_ok"]:
        return {}
    history = s["link_train"]
    ends = tuple(month.end for month in history)
    if not ends or tuple(sorted(set(ends))) != ends or ends[-1] >= s["day"]:
        raise ValueError("LINK_TRAIN_CUTOFF")
    past, _, labels, weights = training_arrays(history)
    now = np.asarray(s["link_features"], dtype=float)
    if (
        past.ndim != 2 or past.shape != (len(labels), 4) or now.ndim != 2
        or now.shape[1] != 4 or len(now) == 0
        or not np.isfinite(past).all() or not np.isfinite(now).all()
        or not np.isin(labels, (0, 1)).all()
    ):
        raise ValueError("LINK_FEATURES_OR_LABELS")
    rate = float(np.average(labels, weights=weights))
    if not 0 < rate < 1:
        raise ValueError("LINK_TRAIN_ONE_CLASS")
    return {
        name: logistic(past[:, cols], labels, weights, now[:, cols], rate)
        for name, cols in COLUMNS.items()
    }
