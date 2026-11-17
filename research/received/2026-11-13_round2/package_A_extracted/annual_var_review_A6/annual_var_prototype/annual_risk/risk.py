"""Terminal-loss VaR and conditional Monte Carlo uncertainty.

All confidence statements require iid paths from a FIXED generator and FIXED
policy. They do not cover model error, historical estimation error, dependence
between real observations, or candidates selected using the same validation
sample. Cross-candidate common random numbers are allowed during selection.
"""

from dataclasses import asdict, dataclass
from collections.abc import Mapping

import numpy as np
from scipy.stats import beta, binom


def _probability(value: float, name: str) -> float:
    if not np.isfinite(value) or not 0 < value < 1:
        raise ValueError(f"{name} must lie strictly between zero and one")
    return float(value)


def _loss_array(losses) -> np.ndarray:
    losses = np.asarray(losses, dtype=float)
    if losses.ndim != 1 or losses.size == 0 or not np.all(np.isfinite(losses)):
        raise ValueError("losses must be a nonempty finite one-dimensional array")
    return losses


def empirical_var(losses, alpha: float) -> float:
    """Generalized inverse of the empirical loss CDF; losses may be negative.

    A6: choose the smallest rank whose FLOAT empirical frequency k/n >= alpha.
    Multiplication n*alpha alone may round to an integer and choose the wrong
    side of an ECDF jump (e.g. nextafter(1/3,1), n=3). Neighbor correction
    preserves conventional alpha=.9 for n=10 while resolving that boundary.
    """
    values = _loss_array(losses)
    alpha = _probability(alpha, "alpha")
    n = len(values)
    rank = min(n, max(1, int(np.ceil(n * alpha))))
    while rank < n and rank / n < alpha:
        rank += 1
    while rank > 1 and (rank - 1) / n >= alpha:
        rank -= 1
    return float(np.partition(values, rank - 1)[rank - 1])


def quantile_interval(losses, alpha: float, confidence: float) -> tuple[float, float]:
    """Distribution-free binomial order-statistic interval for the quantile.

    For n ordered observations X_(1),...,X_(n), set X_(0)=-inf,
    X_(n+1)=+inf. For K~Binom(n,alpha), take
        l = ppf((1-confidence)/2),
        u = ppf(1-(1-confidence)/2)+1.
    Then [X_(l),X_(u)] has coverage at least confidence for iid observations
    (conservative with atoms). Bounds remain unbounded when n cannot support
    a finite interval: clipping them to the observed extremes is invalid.
    """
    ordered = np.sort(_loss_array(losses))
    alpha = _probability(alpha, "alpha")
    confidence = _probability(confidence, "confidence")
    tail = (1 - confidence) / 2
    n = len(ordered)
    lower_order = int(binom.ppf(tail, n, alpha))
    upper_order = int(binom.ppf(1 - tail, n, alpha)) + 1
    lower = float(ordered[lower_order - 1]) if lower_order > 0 else -np.inf
    upper = float(ordered[upper_order - 1]) if upper_order <= n else np.inf
    return lower, upper


def exceedance_upper_bound(exceedances: int, n_paths: int, confidence: float) -> float:
    """One-sided exact Clopper-Pearson upper bound on a Bernoulli probability."""
    if any(isinstance(v, (bool, np.bool_)) or not isinstance(v, (int, np.integer))
           for v in (exceedances, n_paths)):
        raise ValueError("exceedances and n_paths must be integers")
    if n_paths < 1 or not 0 <= exceedances <= n_paths:
        raise ValueError("require n_paths > 0 and 0 <= exceedances <= n_paths")
    confidence = _probability(confidence, "confidence")
    if exceedances == n_paths:
        return 1.0
    return float(beta.ppf(confidence, exceedances + 1, n_paths - exceedances))


@dataclass(frozen=True)
class RiskSummary:
    n_paths: int
    alpha: float
    loss_limit: float
    confidence: float
    empirical_var: float
    quantile_ci_low: float
    quantile_ci_high: float
    exceedances: int
    exceedance_rate: float
    exceedance_rate_upper: float
    model_limit_confirmed: bool

    def to_dict(self) -> dict:
        """JSON-safe: infinite quantile endpoints are explicit strings."""
        result = asdict(self)
        for key, value in result.items():
            if isinstance(value, float) and not np.isfinite(value):
                result[key] = "+infinity" if value > 0 else "-infinity"
        result["uncertainty_scope"] = (
            "iid Monte Carlo conditional on a fixed generator and policy; "
            "not real-market/model uncertainty"
        )
        return result


def summarize_risk(losses, alpha: float, loss_limit: float, confidence: float) -> RiskSummary:
    values = _loss_array(losses)
    alpha = _probability(alpha, "alpha")
    confidence = _probability(confidence, "confidence")
    if not np.isfinite(loss_limit) or loss_limit < 0:
        raise ValueError("loss_limit must be a finite, nonnegative monetary amount")
    low, high = quantile_interval(values, alpha, confidence)
    count = int(np.count_nonzero(values > loss_limit))  # strict: equality is allowed
    upper = exceedance_upper_bound(count, len(values), confidence)
    return RiskSummary(
        n_paths=len(values), alpha=alpha, loss_limit=float(loss_limit), confidence=confidence,
        empirical_var=empirical_var(values, alpha), quantile_ci_low=low, quantile_ci_high=high,
        exceedances=count, exceedance_rate=count / len(values), exceedance_rate_upper=upper,
        model_limit_confirmed=bool(upper <= 1 - alpha),
    )


def choose_candidate(
    selection_losses: Mapping[float, np.ndarray], alpha: float, loss_limit: float
) -> float | None:
    """Largest grid fraction with empirical VaR <= limit on SELECTION paths.

    Every candidate is evaluated. This is not a global optimum, a monotonic
    search, or a confidence-qualified validation result. Freeze this choice,
    then evaluate it once on a separately generated validation sample. Do not
    use failed validation outcomes to choose another candidate on that sample.
    """
    alpha = _probability(alpha, "alpha")
    if not selection_losses:
        raise ValueError("selection_losses must contain at least one candidate")
    if not np.isfinite(loss_limit) or loss_limit < 0:
        raise ValueError("loss_limit must be finite and nonnegative")
    feasible = []
    for fraction, values in selection_losses.items():
        if not np.isfinite(fraction) or not 0 <= fraction <= 1:
            raise ValueError("candidate fractions must lie in [0,1]")
        if empirical_var(values, alpha) <= loss_limit:
            feasible.append(float(fraction))
    return max(feasible) if feasible else None
