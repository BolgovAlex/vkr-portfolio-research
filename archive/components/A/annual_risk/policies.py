"""Illustrative causal policies, NOT research Kelly/Markowitz implementations.

The policies receive an Observation containing an owned copy of the available
history. They do not receive a market path, its random seed, or future labels.
Weights describe the post-cost ACTIVE account; the protected reserve is not a
tradable weight. A future research allocator must account for the reserve when
optimizing total-portfolio log wealth.
"""
from __future__ import annotations

import operator
from typing import Iterable

import numpy as np

from .contracts import Observation, TargetWeights, validated_weights


def _positive_integer(value: int, name: str) -> int:
    if isinstance(value, (bool, np.bool_)):
        raise ValueError(f"{name} must be a positive integer")
    try:
        result = operator.index(value)
    except TypeError as exc:
        raise ValueError(f"{name} must be a positive integer") from exc
    if result < 1:
        raise ValueError(f"{name} must be a positive integer")
    return result


def _history(history_gross: np.ndarray) -> np.ndarray:
    history = np.asarray(history_gross, dtype=float)
    if history.ndim != 2 or history.shape[1] == 0:
        raise ValueError("history_gross must have shape (available_rows, assets)")
    if not np.all(np.isfinite(history)) or np.any(history <= 0):
        raise ValueError("history gross returns must be finite and positive")
    return history


def _cash(n_assets: int) -> TargetWeights:
    return TargetWeights(risky_weights=(0.0,) * n_assets)


def _best_positive(scores: np.ndarray) -> TargetWeights:
    """A deliberately elementary test rule: best positive forecast, else cash."""
    weights = np.zeros(len(scores), dtype=float)
    best = int(np.argmax(scores))
    if scores[best] > 0:
        weights[best] = 1.0
    return TargetWeights(risky_weights=tuple(float(x) for x in weights))


class CashOnly:
    """Keep the whole active account in zero-interest cash."""

    def decide(self, observation: Observation) -> TargetWeights:
        return _cash(len(observation.prices))


class BuyAndHold:
    """Trade once, then keep units unchanged until engine-level liquidation."""

    def __init__(self, weights: Iterable[float]) -> None:
        self.weights = tuple(map(float, validated_weights(tuple(weights))))
        self._bought = False

    def decide(self, observation: Observation) -> TargetWeights | None:
        if len(self.weights) != len(observation.prices):
            raise ValueError("weights and observation asset counts differ")
        if self._bought:
            return None
        self._bought = True
        return TargetWeights(risky_weights=self.weights)


class PastSignPolicy:
    """A causal mechanics test: hold the asset with best positive past momentum.

    This rule is intentionally not an investment recommendation or an allocator
    derived from the thesis objectives. It has no training procedure.
    """

    def __init__(self, lookback: int = 1) -> None:
        self.lookback = _positive_integer(lookback, "lookback")

    def decide(self, observation: Observation) -> TargetWeights:
        history = _history(observation.history_gross)
        if history.shape[1] != len(observation.prices):
            raise ValueError("history and observation asset counts differ")
        if len(history) < self.lookback:
            return _cash(len(observation.prices))
        scores = np.log(history[-self.lookback:]).sum(axis=0)
        return _best_positive(scores)


def completed_examples(
    history_gross: np.ndarray, lookback: int, horizon: int
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Return only training pairs whose full forward label is already known.

    If the available return rows are 0,...,n-1, a feature at boundary ``start``
    uses rows [start-lookback:start]. Its label uses [start:start+horizon].
    ``end <= n`` is required. Endpoints are counts of rows, NOT row indices.
    Label intervals do not overlap and are anchored at the fixed lookback.

    Returns X, y of shape (examples, assets), and integer starts/ends. No scaler
    is estimated; the toy Ridge below fits each asset separately with one
    cumulative log-return feature and an unpenalized intercept.
    """
    history = _history(history_gross)
    lookback = _positive_integer(lookback, "lookback")
    horizon = _positive_integer(horizon, "horizon")
    n, assets = history.shape
    starts = np.arange(lookback, n - horizon + 1, horizon, dtype=np.int64)
    ends = starts + horizon
    if starts.size == 0:
        empty = np.empty((0, assets), dtype=float)
        return empty.copy(), empty.copy(), starts, ends
    cumulative = np.vstack((np.zeros((1, assets)), np.cumsum(np.log(history), axis=0)))
    features = cumulative[starts] - cumulative[starts - lookback]
    labels = cumulative[ends] - cumulative[starts]
    return features, labels, starts, ends


class ToyRidgePolicy:
    """Minimal retraining demonstration; NOT a finished research strategy.

    Each asset has one lagged feature and a separate Ridge slope/intercept.
    The trading rule chooses the largest strictly positive prediction or cash.
    It is not Kelly, Markowitz, pooled ML, model selection, or uncertainty-aware
    execution. ``refit=False`` attempts fitting only at the first decision;
    if there are fewer than two completed pairs then, it remains in cash for
    the whole replay. ``refit=True`` retries on every decision boundary.

    Hyperparameters never change during replay. New instances must be created
    for different paths/candidates. ``audit`` contains fit attempts, including
    failed attempts with ``fitted=False``, and their completed label boundaries.
    """

    def __init__(self, lookback: int, horizon: int, penalty: float, refit: bool) -> None:
        self.lookback = _positive_integer(lookback, "lookback")
        self.horizon = _positive_integer(horizon, "horizon")
        self.penalty = float(penalty)
        if not np.isfinite(self.penalty) or self.penalty < 0:
            raise ValueError("penalty must be finite and nonnegative")
        if not isinstance(refit, (bool, np.bool_)):
            raise ValueError("refit must be boolean")
        self.refit = bool(refit)
        self.coef_: np.ndarray | None = None
        self.intercept_: np.ndarray | None = None
        self.last_prediction_: np.ndarray | None = None
        self.audit: list[dict] = []
        self._initial_fit_attempted = False

    def _fit(self, observation: Observation, history: np.ndarray) -> None:
        X, y, starts, ends = completed_examples(history, self.lookback, self.horizon)
        enough = len(X) >= 2
        self.audit.append({
            "step": int(observation.step),
            "available_rows": int(len(history)),
            "label_starts": starts.tolist(),
            "label_ends": ends.tolist(),
            "n_examples": int(len(X)),
            "fitted": enough,
        })
        self._initial_fit_attempted = True
        if not enough:
            return
        x_mean, y_mean = X.mean(axis=0), y.mean(axis=0)
        xc, yc = X - x_mean, y - y_mean
        denominator = (xc * xc).sum(axis=0) + self.penalty
        numerator = (xc * yc).sum(axis=0)
        # With zero penalty and a constant feature, choose zero slope and the
        # sample mean intercept: deterministic, finite OLS fallback.
        self.coef_ = np.divide(
            numerator, denominator, out=np.zeros_like(numerator), where=denominator > 0
        )
        self.intercept_ = y_mean - self.coef_ * x_mean

    def decide(self, observation: Observation) -> TargetWeights:
        history = _history(observation.history_gross)
        assets = len(observation.prices)
        if history.shape[1] != assets:
            raise ValueError("history and observation asset counts differ")
        if self.refit or not self._initial_fit_attempted:
            self._fit(observation, history)
        if self.coef_ is None or len(history) < self.lookback:
            self.last_prediction_ = None
            return _cash(assets)
        if len(self.coef_) != assets:
            raise ValueError("reuse of a trained policy with different assets is invalid")
        feature = np.log(history[-self.lookback:]).sum(axis=0)
        self.last_prediction_ = self.intercept_ + self.coef_ * feature
        return _best_positive(self.last_prediction_)
