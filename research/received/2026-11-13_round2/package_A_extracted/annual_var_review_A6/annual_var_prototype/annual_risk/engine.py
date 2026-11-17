"""Forward simulation of decisions on revealed prefixes, with a fixed C and T.

At boundary k the investor knows only warmup and gross_returns[:k]. It trades at
P_k. Only afterwards is gross_returns[k] revealed and P_{k+1} marked. In these
technical price examples next Open equals preceding Close: there is no distinct
overnight/execution-price model. A month is a configurable number of steps.
"""

from dataclasses import dataclass
from typing import Callable

import numpy as np

from .contracts import Observation, Strategy
from .events import CorporateActionHandler, NoCorporateActions
from .ledger import PortfolioState, TradeRecord, check_state, execute_target, fee_vector, liquidate


@dataclass(frozen=True)
class SimulationConfig:
    initial_capital: float
    risky_fraction: float
    fee_rate: float | tuple[float, ...]
    rebalance_every: int = 21
    initial_price: float = 100.0


@dataclass(frozen=True)
class DecisionRecord:
    step: int
    history_rows: int
    target_weights: tuple[float, ...] | None


@dataclass(frozen=True)
class PortfolioSnapshot:
    step: int
    wealth: float
    active_cash: float
    reserve: float
    units: tuple[float, ...]
    prices: tuple[float, ...]


@dataclass(frozen=True)
class SimulationResult:
    initial_capital: float
    terminal_wealth: float
    loss: float
    reserve: float
    total_fees: float
    trades: tuple[TradeRecord, ...]
    decisions: tuple[DecisionRecord, ...]
    snapshots: tuple[PortfolioSnapshot, ...]
    policy_audit: tuple[dict, ...]


def _validate_config(config: SimulationConfig) -> None:
    if not np.isfinite(config.initial_capital) or config.initial_capital <= 0:
        raise ValueError("initial_capital must be positive and finite")
    if not np.isfinite(config.risky_fraction) or not 0 <= config.risky_fraction <= 1:
        raise ValueError("risky_fraction must be in [0,1]")
    if isinstance(config.rebalance_every, bool) or not isinstance(config.rebalance_every, (int, np.integer)) or config.rebalance_every < 1:
        raise ValueError("rebalance_every must be a positive integer")
    if not np.isfinite(config.initial_price) or config.initial_price <= 0:
        raise ValueError("initial_price must be positive and finite")


def simulate_path(
    gross_returns: np.ndarray,
    *,
    config: SimulationConfig,
    strategy_factory: Callable[[], Strategy],
    warmup_gross: np.ndarray | None = None,
    record_trace: bool = True,
    corporate_actions: CorporateActionHandler | None = None,
) -> SimulationResult:
    """Simulate ONE fully specified policy; a fresh policy is created per path.

The event adapter, if any, must also be fresh/stateless for each invocation.
History copies contain no array view of the unseen future. Strategies are
ordinary trusted Python: this API is not a security sandbox.
"""
    _validate_config(config)
    returns = np.asarray(gross_returns, dtype=float)
    if returns.ndim != 2 or min(returns.shape) < 1:
        raise ValueError("gross_returns must have shape (positive days, positive assets)")
    if not np.all(np.isfinite(returns)) or np.any(returns <= 0):
        raise ValueError("finite strictly positive gross price returns required")
    horizon, n_assets = returns.shape
    warmup = np.empty((0, n_assets)) if warmup_gross is None else np.asarray(warmup_gross, dtype=float)
    if warmup.ndim != 2 or warmup.shape[1] != n_assets:
        raise ValueError("warmup asset dimensions must match the path")
    if not np.all(np.isfinite(warmup)) or np.any(warmup <= 0):
        raise ValueError("invalid warmup gross returns")
    fees = fee_vector(config.fee_rate, n_assets)
    prices = np.full(n_assets, config.initial_price, dtype=float)
    active_initial = config.risky_fraction * config.initial_capital
    # A6: conserve initial cash exactly at floating precision. Merely replacing
    # (1-f)*C with C-f*C is insufficient for e.g. C=1234.57,f=.1. Compute the
    # smaller account as C minus the larger: by Sterbenz's lemma that
    # subtraction is exact, so their rounded sum is exactly C. The active
    # allocation may differ from f*C by at most rounding at the scale of C.
    # Do not blur the statistically strict event loss>L to hide this issue.
    locked_reserve = config.initial_capital - active_initial
    if active_initial <= locked_reserve:
        active_initial = config.initial_capital - locked_reserve
    if active_initial + locked_reserve != config.initial_capital:
        raise ArithmeticError("initial cash split failed to conserve capital")
    state = PortfolioState(
        active_initial,
        locked_reserve,
        np.zeros(n_assets),
    )
    strategy = strategy_factory()
    event_handler = corporate_actions if corporate_actions is not None else NoCorporateActions()
    # Only already revealed rows are filled. No future rows are exposed to decide.
    available_history = np.empty((len(warmup) + horizon, n_assets))
    available_history[:len(warmup)] = warmup
    trades: list[TradeRecord] = []
    decisions: list[DecisionRecord] = []
    snapshots: list[PortfolioSnapshot] = []
    total_fees = 0.0

    def snapshot(step: int) -> None:
        if record_trace:
            snapshots.append(PortfolioSnapshot(
                step, state.wealth(prices), state.active_cash, state.reserve,
                tuple(map(float, state.units)), tuple(map(float, prices)),
            ))

    for step in range(horizon):
        if step % config.rebalance_every == 0:
            visible_rows = len(warmup) + step
            history_copy = available_history[:visible_rows].copy()
            history_copy.setflags(write=False)
            observation = Observation(
                step, history_copy, tuple(map(float, prices)),
                tuple(map(float, state.units)), state.active_cash, state.reserve,
                config.initial_capital, horizon,
            )
            target = strategy.decide(observation)
            if record_trace:
                decisions.append(DecisionRecord(
                    step, visible_rows, None if target is None else tuple(target.risky_weights),
                ))
            if target is not None:
                trade = execute_target(state, prices, target, fees, step)
                total_fees += trade.fee
                if record_trace:
                    trades.append(trade)
        snapshot(step)
        next_prices = prices * returns[step]
        event_handler.apply_boundary(
            step=step + 1, state=state,
            previous_prices=prices.copy(), next_prices=next_prices.copy(),
        )
        if state.reserve != locked_reserve:
            raise ValueError("event handler changed the locked reserve")
        prices = next_prices
        check_state(state, prices)
        available_history[len(warmup) + step] = returns[step]
    trade = liquidate(state, prices, fees, horizon)
    total_fees += trade.fee
    if record_trace:
        trades.append(trade)
    snapshot(horizon)
    final = state.wealth(prices)
    return SimulationResult(
        config.initial_capital, final, config.initial_capital - final,
        state.reserve, total_fees, tuple(trades), tuple(decisions), tuple(snapshots),
        tuple(getattr(strategy, "audit", ())) if record_trace else (),
    )


def simulate_losses(
    paths: np.ndarray,
    *,
    config: SimulationConfig,
    strategy_factory: Callable[[], Strategy],
    warmup_gross: np.ndarray | None = None,
) -> np.ndarray:
    """Terminal losses for independent market paths; no full traces retained."""
    paths = np.asarray(paths, dtype=float)
    if paths.ndim != 3 or paths.shape[0] < 1:
        raise ValueError("paths must have shape (positive paths, days, assets)")
    return np.array([
        simulate_path(path, config=config, strategy_factory=strategy_factory,
                      warmup_gross=warmup_gross, record_trace=False).loss
        for path in paths
    ])
