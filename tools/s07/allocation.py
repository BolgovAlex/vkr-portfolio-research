"""Continuous allocations on a common joint distribution of simple returns.

Positions and fees are fractions of pretrade NAV. Concentration and risky
limits are fractions of postfee NAV. Cash earns one fixed return per decision.
"""

from dataclasses import dataclass

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, linprog, minimize
from threadpoolctl import threadpool_limits


WEIGHT_TOLERANCE = 1e-9
OPTIMALITY_TOLERANCE = 1e-7
LINEAR_OPTIONS = {'primal_feasibility_tolerance': 1e-10, 'dual_feasibility_tolerance': 1e-10}


@dataclass(frozen=True)
class AllocationResult:
    weights: np.ndarray | None
    cash_weight: float | None
    objective: float | None
    success: bool
    status: str
    message: str
    iterations: int
    min_gross: float | None
    turnover: float | None
    fee_fraction: float | None
    optimality_gap: float | None = None


def _probabilities(values, size):
    probabilities = np.asarray(values, dtype=float)
    if probabilities.shape != (size,) or not np.isfinite(probabilities).all():
        raise ValueError('One finite probability per scenario is required')
    mass = probabilities.sum()
    if (probabilities < 0).any() or abs(mass - 1.0) > 1e-10:
        raise ValueError('Scenario probabilities must be nonnegative and sum to one')
    return probabilities / mass


def _pretrade_weights(values, size):
    weights = np.zeros(size) if values is None else np.asarray(values, dtype=float)
    if (weights.shape != (size,) or not np.isfinite(weights).all()
            or (weights < 0).any() or weights.sum() > 1.0 + WEIGHT_TOLERANCE):
        raise ValueError('Pretrade weights must be finite, long-only and fully funded')
    return weights


def _scenarios(values, cash_return, fee_rate):
    returns = np.asarray(values, dtype=float)
    if (returns.ndim != 2 or len(returns) == 0 or not np.isfinite(returns).all()
            or (returns < -1).any()):
        raise ValueError('Scenario returns must be a nonempty finite matrix with no value below -100%')
    if not np.isfinite(cash_return) or cash_return <= -1:
        raise ValueError('Cash return must be finite and greater than -100%')
    if not 0 <= fee_rate < 1:
        raise ValueError('Fee rate must be in [0, 1)')
    return returns


def portfolio_gross(scenario_returns, weights, *, cash_return=0.0, current_weights=None, fee_rate=0.0):
    """Evaluate G for any specified weights, including a proposed deal or hold."""
    returns = _scenarios(scenario_returns, cash_return, fee_rate)
    current = _pretrade_weights(current_weights, returns.shape[1])
    weights = np.asarray(weights, dtype=float)
    if weights.shape != current.shape or not np.isfinite(weights).all():
        raise ValueError('One finite proposed weight per scenario column is required')
    fee = fee_rate * np.abs(weights - current).sum()
    return (1 - fee) * (1 + cash_return) + (returns - cash_return) @ weights


def portfolio_objective(method, gross, probabilities, *, gamma=3.0):
    """Score a common vector of terminal portfolio multipliers."""
    gross = np.asarray(gross, dtype=float)
    if gross.ndim != 1 or not np.isfinite(gross).all() or (gross <= 0).any():
        raise ValueError('A positive finite portfolio multiplier is required in every scenario')
    probabilities = _probabilities(probabilities, len(gross))
    if method == 'kelly':
        return float(probabilities @ np.log(gross))
    if method == 'markowitz' and np.isfinite(gamma) and gamma >= 0:
        returns = gross - 1
        mean = probabilities @ returns
        return float(mean - gamma / 2 * (probabilities @ (returns - mean) ** 2))
    raise ValueError('Use kelly or markowitz with nonnegative finite gamma')


def _failure(status, message, iterations=0, gap=None):
    return AllocationResult(None, None, None, False, status, message, iterations, None, None, None, gap)


def _allocation_result(method, weights, returns, probabilities, current, caps, risky_cap,
                       cash_return, fee_rate, min_gross, gamma, iterations, message, gap=None):
    turnover = float(np.abs(weights - current).sum())
    fee = fee_rate * turnover
    cash = float(1 - fee - weights.sum())
    gross = (1 - fee) * (1 + cash_return) + (returns - cash_return) @ weights
    smallest = float(gross.min())
    if (not np.isfinite(weights).all() or not np.isfinite(gross).all() or (weights < 0).any()
            or cash < -WEIGHT_TOLERANCE or smallest <= 0
            or smallest < min_gross - max(1e-14, 1e-10 * min(1.0, min_gross))
            or (weights > caps * (1 - fee) + WEIGHT_TOLERANCE).any()
            or weights.sum() > risky_cap * (1 - fee) + WEIGHT_TOLERANCE):
        return _failure('infeasible', 'Allocation violates cash, concentration, risky exposure or scenario gross limits',
                        iterations, gap)
    objective = portfolio_objective(method, gross, probabilities, gamma=gamma) if method in ('kelly', 'markowitz') else None
    return AllocationResult(weights, max(0.0, cash), objective, True, 'ok', message, iterations,
                            smallest, turnover, fee, gap)


def _linear_model(excess, current, caps, risky_cap, cash_gross, fee_rate, min_gross):
    """Represent turnover with auxiliary variables for sales of held names.

    Let s_i >= current_i - weight_i and s_i >= 0. Turnover is then
    sum(weight - current) + 2 * sum(s). Any excess fee is dominated for both
    objectives and for the linear constraints on the postfee capital.
    """
    count = len(caps)
    held = np.flatnonzero(current > 0) if fee_rate else np.empty(0, dtype=int)
    size = count + len(held)
    fee_gradient = np.full(size, fee_rate)
    fee_gradient[count:] *= 2
    starting_nav = 1 + fee_rate * current.sum()
    gross_gradient = np.zeros((len(excess), size))
    gross_gradient[:, :count] = excess
    gross_gradient -= cash_gross * fee_gradient
    gross_constant = cash_gross * starting_nav

    asset_weight = np.eye(count, size)
    rows = [asset_weight.sum(axis=0)[None, :] + risky_cap * fee_gradient]
    rhs = [np.array([risky_cap * starting_nav])]
    if fee_rate:
        rows.append(asset_weight + caps[:, None] * fee_gradient)
        rhs.append(caps * starting_nav)
    if len(held):
        sells = asset_weight[held].copy()
        sells[np.arange(len(held)), count + np.arange(len(held))] = 1
        rows.append(-sells)
        rhs.append(-current[held])

    # A conservative lower bound eliminates redundant scenario rows in most
    # real inputs. Include all scenarios in the final feasibility check.
    worst_gross = cash_gross + min(0.0, float(excess.min()))
    if worst_gross * max(0, 1 - fee_rate * (1 + current.sum())) < min_gross:
        rows.append(-gross_gradient)
        rhs.append(np.full(len(excess), gross_constant - min_gross))
    upper = np.concatenate((caps, current[held]))
    initial = np.minimum(caps, current)
    if initial.sum() > risky_cap:
        initial *= risky_cap / initial.sum()
    initial *= max(0.0, 1 - fee_rate * current.sum())
    start = np.concatenate((initial, current[held] - initial[held]))
    return gross_constant, gross_gradient, np.vstack(rows), np.concatenate(rhs), upper, start, held


def _objective_and_gradient(method, constant, gradient, probabilities, gamma, min_gross):
    if method == 'kelly':
        def objective(weights):
            # A linear continuation keeps trial steps outside the log domain
            # finite. Accepted solutions are independently checked above zero.
            gross = constant + gradient @ weights
            denominator = np.maximum(min_gross, gross)
            log = np.log(denominator) + (gross - denominator) / denominator
            return -float(probabilities @ log), -(probabilities / denominator) @ gradient
        return objective

    mean_gradient = probabilities @ gradient
    centered = gradient - mean_gradient
    covariance = centered.T @ (probabilities[:, None] * centered)

    def objective(weights):
        penalty_gradient = gamma * (covariance @ weights)
        return (1 - constant - float(weights @ (mean_gradient - penalty_gradient / 2)),
                penalty_gradient - mean_gradient)
    return objective


def solve_allocation(method, scenario_returns, probabilities, *, cash_return=0.0, max_weight=0.1,
                     max_risky_weight=1.0, gamma=3.0, current_weights=None, fee_rate=0.0,
                     min_gross=1e-9):
    """Solve Kelly or Markowitz, or form the equal-weight or cash control.

    Equal weights are assigned to all names with a positive cap, as far as
    the smallest of their caps and the common budget allow. A zero cap can
    represent a mandatory sale from a departing name in the common universe.
    Invalid inputs and numerical failures return diagnostic statuses without
    usable weights. The optimality gap bounds loss in the objective value.
    """
    try:
        returns = _scenarios(scenario_returns, cash_return, fee_rate)
        probabilities = _probabilities(probabilities, len(returns))
        current = _pretrade_weights(current_weights, returns.shape[1])
        caps = np.broadcast_to(np.asarray(max_weight, dtype=float), current.shape)
        if (not np.isfinite(caps).all() or (caps < 0).any() or (caps > 1).any()
                or not 0 <= max_risky_weight <= 1):
            raise ValueError('Weight limits must be in [0, 1]')
        if method not in ('kelly', 'markowitz', 'equal', 'cash'):
            raise ValueError('Unknown allocation method')
        if not np.isfinite(gamma) or gamma < 0 or not np.isfinite(min_gross) or min_gross <= 0:
            raise ValueError('Gamma must be finite and nonnegative, and min_gross finite and positive')
    except (TypeError, ValueError) as exc:
        return _failure('invalid_input', f'Invalid allocation input: {exc}')

    def result(weights, message, iterations=0, gap=None):
        return _allocation_result(method, weights, returns, probabilities, current, caps, max_risky_weight,
                                  cash_return, fee_rate, min_gross, gamma, iterations, message, gap)

    eligible = caps > 0
    if method == 'cash' or not eligible.any() or max_risky_weight == 0:
        return result(np.zeros(len(current)), 'Only cash allocated under this policy or these limits')

    with threadpool_limits(limits=1, user_api='blas'):
        constant, gradient, rows, rhs, upper, start, held = _linear_model(
            returns - cash_return, current, caps, max_risky_weight, 1 + cash_return, fee_rate, min_gross,
        )
        if method == 'equal':
            shared_weights = eligible.astype(float)[:, None]
            sales = rows[:, len(current):]
            shared_rows = np.column_stack((rows[:, :len(current)] @ shared_weights, sales))
            limit = min(float(caps[eligible].min()), max_risky_weight / int(eligible.sum()))
            equal_bounds = [(0.0, limit), *zip(np.zeros(len(upper) - len(current)), upper[len(current):])]
            solution = linprog(np.r_[-1.0, np.zeros(sales.shape[1])], A_ub=shared_rows, b_ub=rhs,
                               bounds=equal_bounds, method='highs', options=LINEAR_OPTIONS)
            if not solution.success:
                status = 'infeasible' if solution.status == 2 else 'solver_failed'
                return _failure(status, solution.message, solution.nit)
            return result(eligible * solution.x[0], solution.message, solution.nit)

        linear_bounds = list(zip(np.zeros(len(upper)), upper))
        if (rows @ start > rhs).any():
            feasible = linprog(np.zeros(len(upper)), A_ub=rows, b_ub=rhs, bounds=linear_bounds,
                               method='highs', options=LINEAR_OPTIONS)
            if not feasible.success:
                status = 'infeasible' if feasible.status == 2 else 'solver_failed'
                return _failure(status, feasible.message, feasible.nit)
            start = feasible.x

        objective = _objective_and_gradient(method, constant, gradient, probabilities, gamma, min_gross)
        solution = minimize(objective, start, jac=True, method='SLSQP', bounds=Bounds(0, upper),
                            constraints=LinearConstraint(rows, -np.inf, rhs),
                            options={'ftol': 1e-12, 'maxiter': 300})
        weights = solution.x[:len(current)].copy()
        if not np.isfinite(weights).all():
            return _failure('solver_failed', f'Nonfinite weights: {solution.message}', solution.nit)
        exact_turnover_point = np.concatenate((weights, np.maximum(0, current[held] - weights[held])))
        _, slope = objective(exact_turnover_point)
        if not np.isfinite(slope).all():
            return _failure('solver_failed', f'Nonfinite gradient: {solution.message}', solution.nit)
        certificate = linprog(slope, A_ub=rows, b_ub=rhs, bounds=linear_bounds,
                              method='highs', options=LINEAR_OPTIONS)
        if not certificate.success:
            return _failure('solver_failed', f'Optimality check: {certificate.message}', solution.nit)
        gap = max(0.0, float(slope @ (exact_turnover_point - certificate.x)))
        if gap > OPTIMALITY_TOLERANCE:
            return _failure('solver_failed', f'Optimality gap {gap:.3g}: {solution.message}', solution.nit, gap)

    return result(weights, solution.message, solution.nit, gap)
