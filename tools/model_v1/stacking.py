"""Chronological forecast stacking; no fitting occurs on import.

The caller supplies frozen, genuinely out-of-time base forecasts. This module
never trains a base estimator or manufactures in-sample meta-training inputs.
"""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

KEYS = ['security_id', 'source_symbol', 'signal_date']


def equal_date_weights(dates: pd.Series) -> np.ndarray:
    """Mean-one row weights with equal total mass per forecast date."""
    counts = dates.map(dates.value_counts()).to_numpy(dtype=float)
    weights = 1.0 / counts
    return weights * (len(weights) / weights.sum())


def key_digest(frame: pd.DataFrame) -> str:
    canonical = frame[KEYS].sort_values(KEYS).to_csv(index=False, lineterminator='\n')
    return hashlib.sha256(canonical.encode('utf8')).hexdigest()


def fit_ridge_stack(
    training: pd.DataFrame,
    base_columns: list[str],
    target_column: str,
    alpha: float,
) -> dict:
    """Fit weighted Ridge on past OOF forecasts, with unpenalized intercept.

    Objective: sum_i w_i*(y_i - intercept - z_i@coef)**2
    + alpha*sum_j coef_j**2. Weights have mean one, every date equal mass.
    All means and scales are estimated on this supplied training prefix only.
    Temporal eligibility must already have been checked by the runner.
    """
    if not len(training) or not base_columns or alpha <= 0:
        raise ValueError('Nonempty OOF training and positive frozen alpha required')
    if training.duplicated(KEYS).any():
        raise ValueError('Duplicate OOF keys')
    x = training[base_columns].to_numpy(dtype=float)
    y = training[target_column].to_numpy(dtype=float)
    if not np.isfinite(x).all() or not np.isfinite(y).all():
        raise ValueError('Meta-training forecasts and observed targets must be finite')
    weight = equal_date_weights(training['signal_date'])
    x_mean = np.average(x, axis=0, weights=weight)
    x_scale = np.sqrt(np.average((x - x_mean) ** 2, axis=0, weights=weight))
    x_scale = np.where(x_scale > 1e-12, x_scale, 1.0)
    z = (x - x_mean) / x_scale
    intercept = float(np.average(y, weights=weight))
    lhs = z.T @ (weight[:, None] * z) + alpha * np.eye(len(base_columns))
    rhs = z.T @ (weight * (y - intercept))
    coef = np.linalg.solve(lhs, rhs)
    original_coef = coef / x_scale
    original_intercept = intercept - float(x_mean @ original_coef)
    train_pred = intercept + z @ coef
    date_weight_sum = pd.Series(weight).groupby(training.signal_date.to_numpy()).sum()
    assert np.allclose(date_weight_sum, date_weight_sum.iloc[0], rtol=1e-12, atol=1e-12)
    return {
        'model': 'weighted_ridge_meta', 'base_columns': base_columns,
        'alpha': float(alpha), 'weight_normalization': 'mean_one_equal_total_per_signal_date',
        'standardization_mean': x_mean.tolist(), 'standardization_scale': x_scale.tolist(),
        'standardized_intercept': intercept, 'standardized_coef': coef.tolist(),
        'original_intercept': original_intercept, 'original_coef': original_coef.tolist(),
        'coefficient_sum_original_scale': float(original_coef.sum()),
        'training_rows': len(training), 'training_dates': int(training.signal_date.nunique()),
        'training_signal_min': str(training.signal_date.min()),
        'training_signal_max': str(training.signal_date.max()),
        'training_key_sha256': key_digest(training),
        'weighted_training_mse_diagnostic': float(np.average((y - train_pred) ** 2, weights=weight)),
        'linear_system_lhs': lhs.tolist(), 'linear_system_rhs': rhs.tolist(),
        'linear_system_max_residual': float(np.max(np.abs(lhs @ coef - rhs))),
        'not_portfolio_weights': True,
    }


def predict_ridge_stack(fitted: dict, frame: pd.DataFrame) -> np.ndarray:
    x = frame[fitted['base_columns']].to_numpy(dtype=float)
    if not np.isfinite(x).all():
        raise ValueError('Missing or infinite base forecast; no silent row dropping')
    x_mean = np.asarray(fitted['standardization_mean'], dtype=float)
    x_scale = np.asarray(fitted['standardization_scale'], dtype=float)
    coef = np.asarray(fitted['standardized_coef'], dtype=float)
    prediction = fitted['standardized_intercept'] + ((x - x_mean) / x_scale) @ coef
    direct = fitted['original_intercept'] + x @ np.asarray(fitted['original_coef'])
    if not np.allclose(prediction, direct, rtol=1e-12, atol=1e-12):
        raise ValueError('Standardized and original-scale predictions disagree')
    return prediction


def temporal_meta_training(
    base_forecasts: pd.DataFrame,
    fit_at_utc: str,
    target_column: str,
    base_columns: list[str],
    min_dates: int,
    signal_at_column: str = 'signal_at_utc',
    label_end_column: str = 'label_end_date',
    label_available_column: str = 'label_available_at_utc',
    base_fit_column: str = 'base_fit_at_utc',
    base_train_available_max_column: str = 'base_train_label_available_max_at_utc',
) -> tuple[pd.DataFrame, dict]:
    """Select a strict completed-label OOF prefix, independent of test outcomes."""
    if base_forecasts.duplicated(KEYS).any():
        raise ValueError('Duplicate base forecast keys')
    boundary = pd.Timestamp(fit_at_utc)
    if boundary.tz is None:
        raise ValueError('Timezone-aware meta fit timestamp required')
    signals = pd.to_datetime(base_forecasts[signal_at_column], utc=True)
    ends = pd.to_datetime(base_forecasts[label_end_column], utc=True, errors='coerce')
    available = pd.to_datetime(base_forecasts[label_available_column], utc=True, errors='coerce')
    finite_target = np.isfinite(base_forecasts[target_column].to_numpy(dtype=float))
    eligible = (signals < boundary) & (ends < boundary) & (available < boundary) & finite_target
    training = base_forecasts.loc[eligible].copy()
    if training.signal_date.nunique() < min_dates:
        raise ValueError('Insufficient completed OOF signal dates for the frozen meta protocol')
    x = training[base_columns].to_numpy(dtype=float)
    if not np.isfinite(x).all():
        raise ValueError('Eligible OOF prefix contains missing base forecasts')
    base_fit = pd.to_datetime(training[base_fit_column], utc=True)
    train_max = pd.to_datetime(training[base_train_available_max_column], utc=True)
    own_signals = pd.to_datetime(training[signal_at_column], utc=True)
    if not ((train_max < base_fit) & (base_fit < own_signals) & (base_fit < boundary)).all():
        raise ValueError('Base OOF training chronology failed')
    return training, {
        'meta_fit_at_utc': boundary.isoformat(),
        'meta_training_rows': len(training),
        'meta_training_dates': int(training.signal_date.nunique()),
        'meta_label_available_max_at_utc': pd.to_datetime(training[label_available_column], utc=True).max().isoformat(),
        'meta_label_end_max_date': str(training[label_end_column].max()),
        'base_fit_min_at_utc': base_fit.min().isoformat(),
        'base_fit_max_at_utc': base_fit.max().isoformat(),
        'base_training_label_available_max_at_utc': train_max.max().isoformat(),
        'training_key_sha256': key_digest(training),
        'all_temporal_checks_passed': True,
    }
