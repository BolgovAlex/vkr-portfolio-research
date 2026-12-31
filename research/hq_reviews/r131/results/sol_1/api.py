"""Выпуклая постановка LOG и MV с комиссией и проверкой зазора"""

from fractions import Fraction
from math import fsum, isfinite, nextafter
import warnings

import numpy as np
from scipy.optimize import Bounds, OptimizeWarning, linprog, minimize

FEE = 0.0003
NAME_CAP = 0.1
STOCK_CAP = 0.8
RISK = 1.5
MAX_ITER = 1_000
FTOL = 1e-12
FEAS_TOL = 1e-10
GAP_TOL = 1e-7
LP_TOL = 1e-9
OBJECTIVE_SCALE = 10.0
LOG_FLOOR = 0.1
ROUND_GUARD = 4096 * np.finfo(np.float64).eps


class SolveError(ValueError):
    def __init__(self, reason, *, gap=None, violation=None, iterations=None):
        super().__init__(reason)
        self.reason = reason
        self.gap = gap
        self.violation = violation
        self.iterations = iterations


def _inputs(matrix, c, e, criterion):
    if criterion not in ("LOG", "MV"):
        raise ValueError("Критерий должен быть LOG или MV")
    try:
        values = np.asarray(matrix, dtype=np.float64)
        prior = np.asarray(c, dtype=np.float64)
        excluded = float(e)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Нечисловые сценарии или предыдущие доли") from exc
    if values.ndim != 2 or not values.shape[0] or not 1 <= values.shape[1] <= 16:
        raise ValueError("Нужна непустая матрица от одного до 16 выпусков")
    if prior.shape != (values.shape[1],):
        raise ValueError("Длина c расходится с числом выпусков")
    if not np.isfinite(values).all() or np.any(values < -1):
        raise ValueError("Неконечный сценарий или изменение ниже -1")
    if (
        not np.isfinite(prior).all() or np.any(prior < 0)
        or not isfinite(excluded) or excluded < 0
        or fsum((*prior, excluded)) > 1 + FEAS_TOL
    ):
        raise ValueError("Предыдущие доли вне капитала")
    return values, prior, excluded


def equal_target(c, e):
    """Фиксированная точка равных долей и комиссии для старта SLSQP"""
    n = len(c)
    if not n:
        return ()
    rate = min(NAME_CAP, STOCK_CAP / n)
    capital = 1.0
    for _ in range(10):
        each = rate * capital
        capital = 1 - FEE * (e + fsum(abs(each - previous) for previous in c))
    return (rate * capital,) * n


def _geometry(c, e):
    n = len(c)
    eye = np.eye(n)
    rows = np.zeros((3 * n + 1, 2 * n), dtype=np.float64)
    rows[:n, :n] = eye
    rows[n:2 * n, :n] = -eye
    rows[:n, n:] = -eye
    rows[n:2 * n, n:] = -eye
    rows[2 * n:3 * n, :n] = eye
    rows[2 * n:3 * n, n:] = NAME_CAP * FEE
    rows[-1, :n] = 1
    rows[-1, n:] = STOCK_CAP * FEE
    available = 1 - FEE * e
    rhs = np.r_[c, -c, np.full(n, NAME_CAP * available), STOCK_CAP * available]
    top = np.r_[np.full(n, NAME_CAP), np.maximum(c, NAME_CAP - c)]
    return rows, rhs, top


def _value_grad(matrix, centered, mean, z, e, criterion):
    n, k = matrix.shape
    x = z[:k]
    fee = FEE * (e + fsum(z[k:]))
    if criterion == "LOG":
        gross = 1 - fee + matrix @ x
        safe = np.maximum(gross, LOG_FLOOR)
        # Касательное продолжение вне допустимого диапазона для проб SLSQP
        value = np.mean(np.log(safe) + (gross - safe) / LOG_FLOOR)
        reciprocal = 1 / safe
        gradient = np.r_[matrix.T @ reciprocal / n, np.full(k, -FEE * np.mean(reciprocal))]
    else:
        residuals = centered @ x
        value = mean @ x - fee - RISK * np.mean(residuals ** 2)
        gradient = np.r_[mean - (2 * RISK / n) * (centered.T @ residuals), np.full(k, -FEE)]
    return float(value), gradient


def budget_violation(x, fee):
    """Положительная невязка долей относительно капитала после комиссии"""
    capital = 1 - fee
    return max(0.0, -min(x), max(x) - NAME_CAP * capital, fsum(x) - STOCK_CAP * capital)


def objective_at(matrix, x, c, e, criterion):
    """Критерий для заданных целей, в том числе для контрольного E"""
    data, c, e = _inputs(matrix, c, e, criterion)
    x = np.asarray(x, dtype=np.float64)
    if x.shape != c.shape or not np.isfinite(x).all():
        raise ValueError("Неверная форма или значение заданной цели")
    changes = np.abs(x - c)
    if budget_violation(x, FEE * (e + fsum(changes))) > FEAS_TOL:
        raise ValueError("Заданная цель нарушает ограничения")
    mean = np.mean(data, axis=0)
    value, _ = _value_grad(data, data - mean, mean, np.r_[x, changes], e, criterion)
    if not isfinite(value):
        raise ValueError("Неконечный критерий заданной цели")
    return value


def _dual_ceiling(gradient, rows, rhs, top, reference, multipliers):
    """Верхняя граница касательной при любых неотрицательных множителях"""
    g = [Fraction(float(value)) for value in gradient]
    residual = g.copy()
    rhs_value = Fraction()
    rhs_mass = Fraction()
    for row, bound, multiplier in zip(rows, rhs, multipliers, strict=True):
        if multiplier > 0:
            dual = Fraction(float(multiplier))
            amount = dual * Fraction(float(bound))
            rhs_value += amount
            rhs_mass += abs(amount)
            for column in np.flatnonzero(row):
                residual[column] -= dual * Fraction(float(row[column]))
    limits = [Fraction(float(value)) for value in top]
    box_value = sum(max(value, 0) * bound for value, bound in zip(residual, limits, strict=True))
    anchor = sum(value * Fraction(float(x)) for value, x in zip(g, reference, strict=True))
    bound = float(rhs_value + box_value - anchor)
    magnitude = 1 + float(rhs_mass) + abs(float(anchor)) + float(
        sum((abs(r) + abs(value)) * cap for r, value, cap in zip(residual, g, limits, strict=True))
    )
    return nextafter(max(0.0, bound) + ROUND_GUARD * magnitude, np.inf)


def _certificate(gradient, rows, rhs, top, reference):
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message=r"Unrecognized options detected:.*threads", category=OptimizeWarning)
        dual = linprog(
            -gradient, A_ub=rows, b_ub=rhs, bounds=list(zip(np.zeros(len(top)), top, strict=True)),
            method="highs",
            options={"threads": 1, "dual_feasibility_tolerance": LP_TOL, "primal_feasibility_tolerance": LP_TOL},
        )
    if not dual.success:
        raise SolveError(f"HIGHS_STATUS_{dual.status}")
    marginals = np.asarray(dual.ineqlin.marginals, dtype=np.float64)
    if marginals.shape != rhs.shape or not np.isfinite(marginals).all():
        raise SolveError("HIGHS_NONFINITE_DUAL")
    return _dual_ceiling(gradient, rows, rhs, top, reference, np.maximum(-marginals, 0))


def solve(matrix, c, e, criterion) -> dict:
    """Решить один критерий и проверить результат в долях до комиссии"""
    data, c, e = _inputs(matrix, c, e, criterion)
    k = len(c)
    rows, rhs, top = _geometry(c, e)
    initial = np.asarray(equal_target(c, e))
    z0 = np.r_[initial, np.abs(initial - c)]
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            mean = np.mean(data, axis=0)
            centered = data - mean

            def objective(z):
                value, gradient = _value_grad(data, centered, mean, z, e, criterion)
                return -OBJECTIVE_SCALE * value, -OBJECTIVE_SCALE * gradient

            fit = minimize(
                objective, z0, jac=True, method="SLSQP", bounds=Bounds(np.zeros(2 * k), top),
                constraints={"type": "ineq", "fun": lambda z: rhs - rows @ z, "jac": lambda z: -rows},
                options={"maxiter": MAX_ITER, "ftol": FTOL},
            )
            iterations = int(fit.nit)
            if not fit.success:
                raise SolveError(f"SLSQP_STATUS_{fit.status}", iterations=iterations)
            raw = np.asarray(fit.x, dtype=np.float64)
            if raw.shape != (2 * k,) or not np.isfinite(raw).all():
                raise SolveError("SLSQP_INVALID_POINT", iterations=iterations)
            raw_x = raw[:k]
            if np.min(raw_x) < -FEAS_TOL:
                raise SolveError("NEGATIVE_TARGET", violation=float(-np.min(raw_x)), iterations=iterations)

            x = np.maximum(raw_x, 0.0)
            u = np.abs(x - c)
            reference = np.r_[x, u]
            turnover = e + fsum(u)
            fee = FEE * turnover
            violation = max(
                budget_violation(x, fee),
                float(np.max(rows @ reference - rhs)),
                float(np.max(reference - top)),
            )
            if violation > FEAS_TOL:
                raise SolveError("POST_FEE_INFEASIBLE", violation=violation, iterations=iterations)
            gross = 1 - fee + data @ x
            if np.min(gross) <= LOG_FLOOR:
                raise SolveError("GROSS_OUTSIDE_LOG_DOMAIN", iterations=iterations)
            value, gradient = _value_grad(data, centered, mean, reference, e, criterion)
            if not isfinite(value) or not np.isfinite(gradient).all():
                raise SolveError("NONFINITE_OBJECTIVE", iterations=iterations)
            gap = _certificate(gradient, rows, rhs, top, reference)
            if not isfinite(gap) or gap > GAP_TOL:
                raise SolveError("GAP_ABOVE_TOLERANCE", gap=gap, violation=violation, iterations=iterations)
    except (FloatingPointError, OverflowError) as exc:
        raise SolveError("NONFINITE_ARITHMETIC") from exc

    return {
        "x": tuple(float(weight) for weight in x),
        "turnover": turnover,
        "fee": fee,
        "objective": value,
        "gap": gap,
        "iterations": iterations,
    }
