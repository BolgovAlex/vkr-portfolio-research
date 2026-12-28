"""Joint generators for an explicitly synthetic technical pilot.

Rows are simultaneous, strictly positive daily gross PRICE returns. These
generators do not supply dividends, splits, intraday quotes or calibrated tails.
Stationary bootstrap paths are independent conditional on one fixed library;
they do not create additional independent observations of the real market.
"""

from dataclasses import dataclass

import numpy as np


def _positive_integer(value, name: str) -> int:
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, np.integer)):
        raise ValueError(f"{name} must be a positive integer")
    if value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return int(value)


def _check_gross(values, name: str, dimensions: int) -> np.ndarray:
    values = np.asarray(values, dtype=float)
    if values.ndim != dimensions or any(size == 0 for size in values.shape):
        raise ValueError(f"{name} must be a nonempty {dimensions}D array")
    if not np.all(np.isfinite(values)) or np.any(values <= 0):
        raise ValueError(f"{name} must contain finite, strictly positive gross returns")
    return values


def synthetic_joint_paths(
    n_paths: int,
    n_days: int,
    mean_log_returns,
    cov_log_returns,
    seed: int | np.random.SeedSequence,
) -> np.ndarray:
    """Draw iid daily joint Gaussian log returns, then exponentiate.

    A toy lognormal market, *not* an empirical model recommendation. Both mean
    and covariance are DAILY log-return parameters; no annual scaling is used.
    Singular positive semidefinite covariance matrices are permitted.
    """
    n_paths = _positive_integer(n_paths, "n_paths")
    n_days = _positive_integer(n_days, "n_days")
    mean = np.asarray(mean_log_returns, dtype=float)
    covariance = np.asarray(cov_log_returns, dtype=float)
    if mean.ndim != 1 or mean.size == 0 or not np.all(np.isfinite(mean)):
        raise ValueError("mean_log_returns must be a nonempty finite vector")
    if covariance.shape != (mean.size, mean.size) or not np.all(np.isfinite(covariance)):
        raise ValueError("cov_log_returns has the wrong shape or nonfinite entries")
    # A6: validation is relative to the matrix's OWN scale. An absolute
    # tolerance such as 1e-12 incorrectly accepts e.g. variance = -1e-13;
    # NumPy's SVD could then silently sample from a different PSD matrix.
    scale = float(np.max(np.abs(covariance)))
    if scale > 0:
        relative_tolerance = 64 * np.finfo(float).eps * mean.size
        normalized = covariance / scale
        if np.max(np.abs(normalized - normalized.T)) > relative_tolerance:
            raise ValueError("cov_log_returns must be symmetric relative to its scale")
        normalized = 0.5 * normalized + 0.5 * normalized.T
        eigenvalues, eigenvectors = np.linalg.eigh(normalized)
        if eigenvalues[0] < -relative_tolerance:
            raise ValueError("cov_log_returns must be positive semidefinite")
        covariance = 0.5 * covariance + 0.5 * covariance.T
        if eigenvalues[0] < 0:
            # Explicitly repair only roundoff-sized negative eigenvalues;
            # this is not permission to accept a substantively indefinite input.
            covariance = ((eigenvectors * np.maximum(eigenvalues, 0)) @ eigenvectors.T) * scale
    rng = np.random.default_rng(seed)
    log_returns = rng.multivariate_normal(
        # Our scale-relative validation above replaces NumPy's absolute tol.
        # Keep the original SVD sampling method so ordinary A5 paths reproduce.
        mean, covariance, size=(n_paths, n_days), check_valid="ignore", method="svd"
    )
    with np.errstate(over="ignore", under="ignore"):
        gross = np.exp(log_returns)
    return _check_gross(gross, "generated paths", 3)


@dataclass(frozen=True)
class BootstrapBatch:
    paths: np.ndarray
    indices: np.ndarray


def stationary_bootstrap_paths(
    history_gross,
    n_paths: int,
    n_days: int,
    mean_block_length: float,
    seed: int | np.random.SeedSequence,
) -> BootstrapBatch:
    """Stationary bootstrap with shared row indices across every asset.

    Each path starts at a uniformly drawn row. On each next day, restart at a
    uniform row with probability 1/mean_block_length; otherwise advance one
    row, wrapping around the library. Thus block lengths are geometric.
    The return of indices makes synchrony and block construction auditable.
    """
    history = _check_gross(history_gross, "history_gross", 2)
    n_paths = _positive_integer(n_paths, "n_paths")
    n_days = _positive_integer(n_days, "n_days")
    if not np.isfinite(mean_block_length) or mean_block_length < 1:
        raise ValueError("mean_block_length must be finite and at least one")
    rng = np.random.default_rng(seed)
    n_history = len(history)
    indices = np.empty((n_paths, n_days), dtype=np.int64)
    indices[:, 0] = rng.integers(n_history, size=n_paths)
    restart_probability = 1.0 / float(mean_block_length)
    for day in range(1, n_days):
        restart = rng.random(n_paths) < restart_probability
        fresh = rng.integers(n_history, size=n_paths)
        indices[:, day] = np.where(
            restart, fresh, (indices[:, day - 1] + 1) % n_history
        )
    return BootstrapBatch(paths=history[indices].copy(), indices=indices)
