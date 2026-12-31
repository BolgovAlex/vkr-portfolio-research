"""Последовательная оценка потери прямой связи между сигналами"""

from dataclasses import dataclass

import numpy as np
from scipy.optimize import minimize
from scipy.special import expit
from scipy.stats import rankdata

WARMUP = 24
REQUIRED_FIELDS = ("volatility_21_annualized", "atr_14_pct")


class FitError(ValueError):
    """Фиксированный решатель не подтвердил решение"""


@dataclass(frozen=True)
class Prediction:
    day: str
    end: str
    keys: tuple
    ages: tuple
    features: np.ndarray
    training_days: int
    trained_through: str | None
    status: str
    rate: np.ndarray | None = None
    tenure: np.ndarray | None = None
    logit: np.ndarray | None = None


@dataclass(frozen=True)
class Outcome:
    prediction: Prediction
    next_ready: bool
    y: np.ndarray


@dataclass(frozen=True)
class TrainingDate:
    end: str
    features: np.ndarray
    ages: tuple
    y: np.ndarray


def read_signal(job, previous, columns):
    day, end = job["day"], job["end"]
    keys, links = tuple(job["keys"]), job["links"]
    previous_ages = {} if previous is None else dict(zip(previous.keys, previous.ages, strict=True))
    if day >= end or (previous is not None and day != previous.end):
        raise ValueError("SIGNAL_CALENDAR")
    if (
        bool(keys) != job["ready"] or len(set(keys)) != len(keys)
        or not links.keys() <= set(keys) or not set(links.values()) <= previous_ages.keys()
        or len(set(links.values())) != len(links)
    ):
        raise ValueError("SIGNAL_LINKS")
    ages = tuple(1 + previous_ages.get(links.get(key), 0) for key in keys)
    if not keys:
        return keys, ages, np.empty((0, 4))
    source = np.asarray(job["features"], dtype=np.float64)
    if source.ndim != 2 or source.shape[0] != len(keys) or source.shape[1] <= max(columns):
        raise ValueError("SIGNAL_FEATURE_SHAPE")
    vol, atr = source[:, columns].T
    if not np.isfinite(vol).all() or not np.isfinite(atr).all():
        raise ValueError("SIGNAL_FEATURE_UNKNOWN")
    vol_rank = (rankdata(vol, method="average") - 0.5) / len(keys)
    atr_rank = (rankdata(atr, method="average") - 0.5) / len(keys)
    age_log = np.log1p(ages)
    return keys, ages, np.column_stack((age_log, vol_rank, atr_rank, age_log * vol_rank))


def age_groups(ages):
    ages = np.asarray(ages)
    return np.where(ages == 1, 0, np.where(ages < 4, 1, 2))


def training_arrays(history):
    return (
        np.vstack([month.features for month in history]),
        np.concatenate([month.ages for month in history]),
        np.concatenate([month.y for month in history]),
        np.concatenate([np.full(len(month.y), 1 / len(month.y)) for month in history]),
    )


def baselines(ages, y, weights, current_ages):
    overall = np.average(y, weights=weights)
    groups = age_groups(ages)
    estimates = np.full(3, overall)
    for group in range(3):
        take = groups == group
        if take.any():
            estimates[group] = np.average(y[take], weights=weights[take])
    return np.full(len(current_ages), overall), estimates[age_groups(current_ages)]


def standardize(past, now, weights):
    center = np.average(past, axis=0, weights=weights)
    constant = np.ptp(past, axis=0) == 0
    variance = np.average((past - center) ** 2, axis=0, weights=weights)
    width = np.where(constant, 1, np.sqrt(variance))

    def rescale(values):
        scaled = (values - center) / width
        scaled[:, constant] = 0
        return np.column_stack((np.ones(len(values)), scaled))

    return rescale(past), rescale(now)


def loss_gradient(theta, design, labels, weights):
    scores = design @ theta
    slopes = theta[1:]
    loss = np.dot(weights, np.logaddexp(0.0, (1 - 2 * labels) * scores)) + 0.5 * (slopes @ slopes)
    gradient = design.T @ (weights * (expit(scores) - labels))
    gradient[1:] += slopes
    return loss, gradient


def finish_fit(theta, design, labels, weights):
    """Довести минимум той же функции до заданной точности градиента"""
    if not np.isfinite(theta).all():
        raise FitError("LOGIT_GRADIENT")
    loss, gradient = loss_gradient(theta, design, labels, weights)
    if not np.isfinite(loss) or not np.isfinite(gradient).all():
        raise FitError("LOGIT_GRADIENT")
    ridge = np.eye(len(theta))
    ridge[0, 0] = 0
    for _ in range(8):
        norm = np.max(np.abs(gradient))
        if norm <= 1e-6:
            return theta
        scores = design @ theta
        curvature = weights * expit(scores) * expit(-scores)
        hessian = design.T @ (design * curvature[:, None]) + ridge
        try:
            direction = np.linalg.solve(hessian, gradient)
        except np.linalg.LinAlgError as error:
            raise FitError("LOGIT_GRADIENT") from error
        descent = gradient @ direction
        for attempt in range(20):
            step = 2.0 ** (-attempt)
            candidate = theta - step * direction
            new_loss, new_gradient = loss_gradient(candidate, design, labels, weights)
            new_norm = np.max(np.abs(new_gradient))
            rounding = 8 * np.finfo(float).eps * max(1.0, abs(loss))
            if new_loss <= loss - 1e-4 * step * descent or (
                new_loss <= loss + rounding and new_norm <= norm / 2
            ):
                if new_norm <= 1e-6:
                    return candidate
                theta, loss, gradient = candidate, new_loss, new_gradient
                break
        else:
            raise FitError("LOGIT_GRADIENT")
    raise FitError("LOGIT_GRADIENT")


def logistic(past, labels, weights, now, observed_rate):
    design, current = standardize(past, now, weights)
    initial = np.zeros(design.shape[1])
    initial[0] = np.log(observed_rate / (1 - observed_rate))
    result = minimize(
        loss_gradient, initial, (design, labels, weights), jac=True, method="L-BFGS-B",
        options={"maxiter": 300, "gtol": 1e-10, "ftol": 1e-15},
    )
    theta = finish_fit(result.x, design, labels, weights)
    return expit(current @ theta)


class Forecaster:
    def __init__(self, names):
        self.columns = tuple(names.index(name) for name in REQUIRED_FIELDS)
        self.previous = None
        self.history = []
        self.fit_attempts = 0

    def predict(self, job, keys, ages, features):
        days = len(self.history)
        last = self.history[-1].end if days else None
        if last is not None and last >= job["day"]:
            raise ValueError("FUTURE_TRAINING_LABEL")
        args = job["day"], job["end"], keys, ages, features, days, last
        if not keys:
            return Prediction(*args, "NO_ADMISSION")
        if days < WARMUP:
            return Prediction(*args, "WARMUP")
        past, past_ages, y, weights = training_arrays(self.history)
        rate, tenure = baselines(past_ages, y, weights, ages)
        if y.min() == y.max():
            return Prediction(*args, "ONE_CLASS", rate, tenure)
        self.fit_attempts += 1
        try:
            probability = logistic(past, y, weights, features, rate[0])
        except FitError:
            return Prediction(*args, "FIT_STOP", rate, tenure)
        return Prediction(*args, "OK", rate, tenure, probability)

    def observe(self, job):
        """Сначала прогноз на сегодня, затем доступность ответа вчерашней корзины"""
        keys, ages, features = read_signal(job, self.previous, self.columns)
        current = self.predict(job, keys, ages, features)
        outcome = None
        previous = self.previous
        if previous is not None and previous.keys:
            retained = set(job["links"].values())
            y = np.array([key not in retained for key in previous.keys], dtype=float)
            outcome = Outcome(previous, job["ready"], y)
            self.history.append(TrainingDate(current.day, previous.features, previous.ages, y))
        self.previous = current
        return current, outcome
