"""Fractional units, a locked reserve, and exact proportional trading costs.

The engine uses artificial PRICE returns with no corporate actions by default.
These units must not be interpreted as unadjusted historical share quantities.
"""

from dataclasses import dataclass
import math

import numpy as np
from scipy.optimize import brentq

from .contracts import TargetWeights, validated_weights


@dataclass
class PortfolioState:
    active_cash: float
    reserve: float
    units: np.ndarray

    def active_wealth(self, prices: np.ndarray) -> float:
        return float(self.active_cash + self.units @ prices)

    def wealth(self, prices: np.ndarray) -> float:
        return float(self.reserve + self.active_wealth(prices))


@dataclass(frozen=True)
class TradeRecord:
    step: int
    kind: str
    before_wealth: float
    after_wealth: float
    notional_delta: tuple[float, ...]
    fee: float
    active_cash_after: float
    units_after: tuple[float, ...]


def fee_vector(fee_rate: float | tuple[float, ...], n_assets: int) -> np.ndarray:
    fee = np.asarray(fee_rate, dtype=float)
    if fee.ndim == 0:
        fee = np.repeat(fee, n_assets)
    if fee.shape != (n_assets,) or not np.all(np.isfinite(fee)):
        raise ValueError("fee_rate must be a scalar or a finite vector per asset")
    if np.any((fee < 0) | (fee >= 1)):
        raise ValueError("proportional one-way fees must satisfy 0 <= fee < 1")
    return fee


def check_state(state: PortfolioState, prices: np.ndarray) -> None:
    if not np.all(np.isfinite(prices)) or np.any(prices <= 0):
        raise ValueError("prices must remain finite and strictly positive")
    if not np.all(np.isfinite(state.units)) or np.any(state.units < 0):
        raise ValueError("nonnegative finite fractional holdings required")
    if not np.isfinite(state.active_cash) or state.active_cash < 0:
        raise ValueError("active cash cannot be negative")
    if not np.isfinite(state.reserve) or state.reserve < 0:
        raise ValueError("reserve cannot be negative")
    if not np.isfinite(state.wealth(prices)):
        raise ValueError("non-finite portfolio wealth")


def _check_balance(active_before, active_after, total_before, total_after, cost):
    """Check the active ledger separately from rounding of a large reserve.

    A6: using the active scale to judge subtraction of TOTAL wealth can falsely
    fail at one ULP of a much larger reserve. Conversely, only a total-relative
    tolerance could conceal an active-account error. Keep both checks.
    """
    active_tolerance = 64 * np.finfo(float).eps * max(1.0, active_before, active_after)
    if abs(active_before - cost - active_after) > active_tolerance:
        raise ArithmeticError("active wealth balance failed after transaction")
    total_tolerance = max(active_tolerance, 4 * math.ulp(max(total_before, total_after)))
    if abs(total_before - cost - total_after) > total_tolerance:
        raise ArithmeticError("total wealth balance failed after transaction")


def execute_target(
    state: PortfolioState,
    prices: np.ndarray,
    target: TargetWeights,
    fees: np.ndarray,
    step: int,
) -> TradeRecord:
    """Solve self-financing before buying; never invest all pre-fee wealth.

For active wealth A, pre-trade positions h, post-fee weights w, solve
    A_post + sum_i fee_i * abs(w_i*A_post - h_i) = A.
Afterwards x=w*A_post and cash=A-sum(x)-fees. The locked reserve is untouched.
In normalized units the equation is continuous and strictly increasing because
sum(w)<=1 and every fee<1. Brent's method brackets it on [0,1].
"""
    check_state(state, prices)
    fees = fee_vector(fees, len(prices))
    weights = validated_weights(target.risky_weights, len(prices))
    before = state.wealth(prices)
    positions_before = state.units * prices
    active_before = state.active_wealth(prices)
    if active_before == 0.0:
        post_active = 0.0
    else:
        old_fractions = positions_before / active_before

        def budget_equation(a: float) -> float:
            return float(a + fees @ np.abs(weights * a - old_fractions) - 1.0)

        fraction = brentq(
            budget_equation, 0.0, 1.0,
            xtol=4 * np.finfo(float).eps,
            rtol=4 * np.finfo(float).eps,
        )
        post_active = fraction * active_before
    positions_after = weights * post_active
    delta = positions_after - positions_before
    cost = float(fees @ np.abs(delta))
    cash = float(active_before - positions_after.sum() - cost)
    tolerance = 1e-10 * max(1.0, active_before)
    if cash < -tolerance:
        raise ArithmeticError("self-financing solver produced negative cash")
    # Roundoff only: never use a credit balance to pay fees.
    state.active_cash = max(cash, 0.0)
    state.units = positions_after / prices
    check_state(state, prices)
    after = state.wealth(prices)
    _check_balance(active_before, state.active_wealth(prices), before, after, cost)
    return TradeRecord(
        step, "rebalance", before, after, tuple(map(float, delta)), cost,
        state.active_cash, tuple(map(float, state.units)),
    )


def liquidate(
    state: PortfolioState, prices: np.ndarray, fees: np.ndarray, step: int,
) -> TradeRecord:
    """Final sale at the one fixed endpoint, including sell-side costs."""
    check_state(state, prices)
    fees = fee_vector(fees, len(prices))
    before = state.wealth(prices)
    active_before = state.active_wealth(prices)
    positions = state.units * prices
    cost = float(fees @ positions)
    state.active_cash += float(positions.sum()) - cost
    state.units = np.zeros_like(state.units)
    check_state(state, prices)
    after = state.wealth(prices)
    _check_balance(active_before, state.active_wealth(prices), before, after, cost)
    return TradeRecord(
        step, "liquidation", before, after, tuple(map(float, -positions)),
        cost, state.active_cash, tuple(map(float, state.units)),
    )
