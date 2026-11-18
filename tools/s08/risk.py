"""Risk of a fully simulated policy, conditional on its fixed path generator."""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from math import ceil, fsum, inf, isfinite
from numbers import Integral, Real
from time import monotonic

import numpy as np
from scipy.stats import binom


def _number(value: float, name: str) -> float:
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, Real):
        raise ValueError(f"{name} must be a finite real number")
    try:
        number = float(value)
    except OverflowError as error:
        raise ValueError(f"{name} must be a finite real number") from error
    if not isfinite(number):
        raise ValueError(f"{name} must be a finite real number")
    return number


def _probability(value: float, name: str) -> float:
    value = _number(value, name)
    if not 0 < value < 1:
        raise ValueError(f"{name} must lie strictly between zero and one")
    return value


def _integer(value: int, name: str, minimum: int) -> int:
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, Integral) or value < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}")
    return int(value)


@dataclass(frozen=True)
class RiskConfig:
    """Capital and loss limits use the same monetary units as NAV."""

    capital: float
    horizon_sessions: int
    alpha: float
    loss_limit: float
    confidence: float = 0.95
    capital_floor: float | None = None

    def __post_init__(self) -> None:
        capital = _number(self.capital, "capital")
        limit = _number(self.loss_limit, "loss_limit")
        if capital <= 0 or limit < 0:
            raise ValueError("capital must be positive and loss_limit nonnegative")
        floor = capital - limit
        if self.capital_floor is not None:
            floor = _number(self.capital_floor, "capital_floor")
        object.__setattr__(self, "capital", capital)
        object.__setattr__(self, "horizon_sessions", _integer(self.horizon_sessions, "horizon_sessions", 1))
        object.__setattr__(self, "alpha", _probability(self.alpha, "alpha"))
        object.__setattr__(self, "loss_limit", limit)
        object.__setattr__(self, "confidence", _probability(self.confidence, "confidence"))
        object.__setattr__(self, "capital_floor", floor)


def _ordered_losses(losses) -> np.ndarray:
    values = np.asarray(losses, dtype=float)
    if values.ndim != 1 or values.size == 0 or not np.isfinite(values).all():
        raise ValueError("losses must be a nonempty finite one-dimensional array")
    return np.sort(values)


def _empirical_rank(n: int, alpha: float) -> int:
    """ceil(n*alpha), with ECDF comparisons at floating-point boundaries."""
    rank = ceil(n * alpha)
    if rank / n < alpha:
        rank += 1
    if rank > 1 and (rank - 1) / n >= alpha:
        rank -= 1
    return rank


def empirical_var(losses, alpha: float) -> float:
    """Generalized inverse of the empirical loss CDF, in monetary units."""
    ordered = _ordered_losses(losses)
    rank = _empirical_rank(len(ordered), _probability(alpha, "alpha"))
    return float(ordered[rank - 1])


def _tail_mean(ordered: np.ndarray, alpha: float, rank: int) -> float:
    # Integrate the empirical quantile over (alpha, 1). Tail observations
    # have unit weight, with only the required fraction at the boundary.
    tail = ordered[rank:]
    tail_mass = max(len(tail), len(ordered) * (1 - alpha))
    boundary_weight = (tail_mass - len(tail)) / tail_mass
    return fsum([float(ordered[rank - 1]) * boundary_weight, *(tail / tail_mass)])


def expected_shortfall(losses, alpha: float) -> float:
    """Mean loss in the worst (1-alpha) probability mass, including ties."""
    ordered = _ordered_losses(losses)
    alpha = _probability(alpha, "alpha")
    return _tail_mean(ordered, alpha, _empirical_rank(len(ordered), alpha))


@dataclass(frozen=True)
class QuantileBounds:
    lower: float
    upper: float
    upper_one_sided: float

    @property
    def width(self) -> float:
        return self.upper - self.lower


def _quantile_bounds(ordered: np.ndarray, alpha: float, confidence: float) -> QuantileBounds:
    n = len(ordered)
    tail = (1 - confidence) / 2

    def upper_bound(coverage: float) -> float:
        # Upper rank is the smallest k with P(Bin(n,alpha) < k) >= coverage.
        # For atoms, P(L < population VaR) <= alpha still gives this bound.
        order = int(binom.ppf(coverage, n, alpha)) + 1
        return float(ordered[order - 1]) if order <= n else inf

    lower_order = int(binom.ppf(tail, n, alpha))
    lower = float(ordered[lower_order - 1]) if lower_order > 0 else -inf
    return QuantileBounds(lower, upper_bound(1 - tail), upper_bound(confidence))


def quantile_bounds(losses, alpha: float, confidence: float) -> QuantileBounds:
    """Exact binomial order statistics for an iid sample of losses.

    The two-sided interval allocates half the error probability to each
    tail. The separate upper bound uses the full error probability.
    Both cover at least the requested confidence, including for atoms.
    """
    return _quantile_bounds(
        _ordered_losses(losses),
        _probability(alpha, "alpha"),
        _probability(confidence, "confidence"),
    )


@dataclass(frozen=True)
class RiskSummary:
    n_paths: int
    empirical_var: float
    expected_shortfall: float
    quantile_ci_low: float
    quantile_ci_high: float
    quantile_ci_width: float
    quantile_upper_one_sided: float
    terminal_exceedances: int
    terminal_exceedance_rate: float
    mean_max_drawdown: float
    worst_max_drawdown: float
    floor_touches: int
    floor_touch_rate: float

    def to_dict(self) -> dict:
        summary = asdict(self)
        for name, value in summary.items():
            if value in (inf, -inf):
                summary[name] = "+infinity" if value > 0 else "-infinity"
        return summary


def _summarize(nav: np.ndarray, config: RiskConfig) -> RiskSummary:
    n = len(nav)
    losses = np.sort(config.capital - nav[:, -1])
    bounds = _quantile_bounds(losses, config.alpha, config.confidence)
    rank = _empirical_rank(n, config.alpha)
    exceedances = int(np.count_nonzero(losses > config.loss_limit))
    peaks = np.maximum.accumulate(nav, axis=1)
    drawdowns = np.max(1 - nav / peaks, axis=1)
    floor_touches = int(np.count_nonzero(np.any(nav <= config.capital_floor, axis=1)))
    return RiskSummary(
        n_paths=n,
        empirical_var=float(losses[rank - 1]),
        expected_shortfall=_tail_mean(losses, config.alpha, rank),
        quantile_ci_low=bounds.lower,
        quantile_ci_high=bounds.upper,
        quantile_ci_width=bounds.width,
        quantile_upper_one_sided=bounds.upper_one_sided,
        terminal_exceedances=exceedances,
        terminal_exceedance_rate=exceedances / n,
        mean_max_drawdown=float(np.mean(drawdowns)),
        worst_max_drawdown=float(np.max(drawdowns)),
        floor_touches=floor_touches,
        floor_touch_rate=floor_touches / n,
    )


def _nav_array(path, config: RiskConfig) -> np.ndarray:
    nav = np.asarray(path, dtype=float)
    if nav.shape != (config.horizon_sessions + 1,):
        raise ValueError("path does not contain initial NAV and every session")
    if not np.isfinite(nav).all() or np.any(nav < 0):
        raise ValueError("path contains nonfinite or negative NAV")
    if nav[0] != config.capital:
        raise ValueError("initial NAV must equal configured capital")
    return nav


def summarize_paths(nav_paths, config: RiskConfig) -> RiskSummary:
    """Summarize complete paths with pre-trade initial NAV and daily marks.

    Drawdowns are fractions of running peaks. A floor touch uses <=, including
    the initial mark. Terminal limit exceedance uses > for the monetary loss.
    """
    paths = [_nav_array(path, config) for path in nav_paths]
    if not paths:
        raise ValueError("at least one complete path is required")
    return _summarize(np.stack(paths), config)


@dataclass(frozen=True)
class SimulationBatch:
    """Paths keep their requested index; use None for a failed placeholder."""

    nav_paths: Sequence | np.ndarray
    failures: Mapping[int, str] = field(default_factory=dict)


@dataclass(frozen=True)
class BatchResult:
    fraction: float
    seed: int
    n_requested: int
    n_completed: int
    elapsed_seconds: float
    path_failures: dict[int, str]
    batch_error: str | None
    summary: RiskSummary | None

    def to_dict(self) -> dict:
        result = asdict(self)
        result["summary"] = self.summary.to_dict() if self.summary is not None else None
        return result


@dataclass(frozen=True)
class GridResult:
    config: RiskConfig
    fractions: tuple[float, ...]
    selection_seed: int
    validation_seed: int
    selection_paths: int
    validation_paths: int
    time_budget_seconds: float | None
    elapsed_seconds: float
    status: str
    selected_fraction: float | None
    selection_runs: tuple[BatchResult, ...]
    validation_run: BatchResult | None

    def to_dict(self) -> dict:
        result = asdict(self)
        result["selection_runs"] = [run.to_dict() for run in self.selection_runs]
        result["validation_run"] = self.validation_run.to_dict() if self.validation_run is not None else None
        result["uncertainty_scope"] = (
            "Conditional on iid paths from a fixed generator and policy. "
            "Selection intervals are pointwise diagnostics. The one-sided limit check "
            "uses only the independent validation sample for the frozen candidate."
        )
        return result


def _evaluate(
    simulate: Callable,
    config: RiskConfig,
    fraction: float,
    seed: int,
    count: int,
) -> BatchResult:
    start = monotonic()
    failures = {}
    complete = []
    batch_error = None
    summary = None
    try:
        output = simulate(fraction, seed, count)
        batch = output if isinstance(output, SimulationBatch) else SimulationBatch(output)
        paths = list(batch.nav_paths)
        if len(paths) > count:
            raise ValueError("simulator returned more paths than requested")
        for index, reason in batch.failures.items():
            index = _integer(index, "failure index", 0)
            if index >= count or not isinstance(reason, str) or not reason.strip():
                raise ValueError("each failure needs a requested path index and a nonempty reason")
            failures[index] = reason
        for index in range(count):
            if index in failures:
                continue
            if index >= len(paths):
                failures[index] = "path missing from batch"
                continue
            try:
                complete.append(_nav_array(paths[index], config))
            except (TypeError, ValueError, OverflowError) as error:
                failures[index] = str(error)
        if not failures:
            summary = _summarize(np.stack(complete), config)
    except Exception as error:
        batch_error = f"{type(error).__name__}: {error}"
    return BatchResult(fraction, seed, count, len(complete), monotonic() - start, failures, batch_error, summary)


def run_grid(
    config: RiskConfig,
    fractions: Iterable[float],
    simulate: Callable[[float, int, int], SimulationBatch | Sequence | np.ndarray],
    *,
    selection_seed: int,
    validation_seed: int,
    selection_paths: int,
    validation_paths: int,
    time_budget_seconds: float | None = None,
) -> GridResult:
    """Evaluate the declared grid, then validate a single frozen candidate.

    The simulator must produce independent paths within each seed and use
    independent streams across the two seeds. Selection uses common random
    numbers across fractions. Time is checked between synchronous batches;
    a batch that overruns the budget cannot produce a confirmed decision.
    """
    grid = tuple(_number(fraction, "fraction") for fraction in fractions)
    if not grid or len(set(grid)) != len(grid) or any(not 0 <= value <= 1 for value in grid):
        raise ValueError("fractions must be a nonempty grid of distinct values in [0, 1]")
    selection_seed = _integer(selection_seed, "selection_seed", 0)
    validation_seed = _integer(validation_seed, "validation_seed", 0)
    if selection_seed == validation_seed:
        raise ValueError("selection and validation need distinct seeds")
    selection_paths = _integer(selection_paths, "selection_paths", 1)
    validation_paths = _integer(validation_paths, "validation_paths", 1)
    if time_budget_seconds is not None:
        time_budget_seconds = _number(time_budget_seconds, "time_budget_seconds")
        if time_budget_seconds <= 0:
            raise ValueError("time_budget_seconds must be positive")

    start = monotonic()
    selection_runs = []
    selected = None
    validation = None
    status = "time_budget_exceeded"

    def within_budget() -> bool:
        return time_budget_seconds is None or monotonic() - start <= time_budget_seconds

    for fraction in grid:
        if not within_budget():
            break
        selection_runs.append(_evaluate(simulate, config, fraction, selection_seed, selection_paths))

    if len(selection_runs) == len(grid) and within_budget():
        if any(run.summary is None for run in selection_runs):
            status = "calculation_error"
        else:
            eligible = [
                run.fraction for run in selection_runs
                if run.summary.empirical_var <= config.loss_limit
            ]
            selected = max(eligible, default=None)
            status = "no_grid_candidate"
            if selected is not None:
                validation = _evaluate(simulate, config, selected, validation_seed, validation_paths)
                if not within_budget():
                    status = "time_budget_exceeded"
                elif validation.summary is None:
                    status = "calculation_error"
                elif validation.summary.quantile_upper_one_sided <= config.loss_limit:
                    status = "confirmed"
                else:
                    status = "validation_not_confirmed"

    elapsed = monotonic() - start
    if time_budget_seconds is not None and elapsed > time_budget_seconds:
        status = "time_budget_exceeded"
    return GridResult(
        config=config,
        fractions=grid,
        selection_seed=selection_seed,
        validation_seed=validation_seed,
        selection_paths=selection_paths,
        validation_paths=validation_paths,
        time_budget_seconds=time_budget_seconds,
        elapsed_seconds=elapsed,
        status=status,
        selected_fraction=selected,
        selection_runs=tuple(selection_runs),
        validation_run=validation,
    )
