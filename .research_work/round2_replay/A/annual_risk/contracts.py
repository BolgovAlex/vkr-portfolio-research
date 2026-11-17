"""The only information delivered to a portfolio decision rule.

No full path, generator, seed, or unfinished labels are passed to a strategy.
The copied history is a data-access boundary, not a sandbox for malicious code.
"""

from dataclasses import dataclass
import math
from typing import Protocol

import numpy as np


@dataclass(frozen=True)
class Observation:
    step: int
    history_gross: np.ndarray
    prices: tuple[float, ...]
    units: tuple[float, ...]
    active_cash: float
    reserve: float
    initial_capital: float
    horizon_steps: int


@dataclass(frozen=True)
class TargetWeights:
    """Fractions of ACTIVE wealth AFTER current transaction costs.

Long-only risky weights sum to at most one. The unassigned part is active cash.
This convenience interface is suitable for the toy rules. A real Kelly or
Markowitz adapter must optimize full-portfolio wealth, including the reserve,
and the same transaction costs before converting its solution to these weights.
"""

    risky_weights: tuple[float, ...]


def validated_weights(values, n_assets: int | None = None) -> np.ndarray:
    """Validate long-only weights, tolerating only summation roundoff at one.

    A6: a mathematically unit-sum vector must not be rejected because np.sum
    rounds to 1+1 ULP. Use compensated summation and normalize only a tiny
    overrun (8 eps per asset); genuine leverage and every negative weight fail.
    The same contract is shared by the toy buy-and-hold rule and execution.
    """
    weights = np.asarray(values, dtype=float)
    if weights.ndim != 1 or weights.size == 0 or not np.all(np.isfinite(weights)):
        raise ValueError("weights must be a nonempty finite vector")
    if n_assets is not None and weights.size != n_assets:
        raise ValueError("one target weight is required for each asset")
    if np.any(weights < 0):
        raise ValueError("negative target weights are not allowed")
    total = math.fsum(map(float, weights))
    roundoff = 8 * np.finfo(float).eps * weights.size
    if total > 1.0 + roundoff:
        raise ValueError("long-only target weights must sum to at most one")
    if total > 1.0:
        weights = weights / total
    return weights


class Strategy(Protocol):
    def decide(self, observation: Observation) -> TargetWeights | None:
        """Return target weights, or None to keep quantities unchanged."""
        ...
