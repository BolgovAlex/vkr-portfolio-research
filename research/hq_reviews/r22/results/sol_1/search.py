"""Один численный поиск гипотезы грани, без расчета целой цели"""

import os
import sys

# Каждый CLI-вызов задает число потоков до загрузки BLAS
for variable in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS",
                 "BLIS_NUM_THREADS"):
    os.environ[variable] = "1"

import numpy as np
import scipy
from scipy.optimize import Bounds, LinearConstraint, minimize

from research.mop_dynamic_policy.markowitz_kkt_n3.certificate import FEE, GAMMA, NAME, RISKY


TOLERANCE = 1e-7
OBJECTIVE_SCALE = 1000
MAXITER = 256
FTOL = 1e-12


def check_environment():
    if (sys.implementation.name != "cpython" or sys.version_info[:3] != (3, 13, 2)
            or np.__version__ != "2.3.5" or scipy.__version__ != "1.17.0"
            or (sys.float_info.radix, sys.float_info.mant_dig, sys.float_info.rounds) != (2, 53, 1)):
        raise ImportError("поиск R22 требует CPython 3.13.2, NumPy 2.3.5, SciPy 1.17.0 и binary64")


def epigraph(current, exit_turnover):
    n = len(current)
    eye = np.eye(n)
    ones = np.ones(n)
    fee, name, risky = float(FEE), float(NAME), float(RISKY)
    initial_capital = 1.0 - fee * exit_turnover
    matrix = np.vstack((
        np.column_stack((eye, -eye)),
        np.column_stack((-eye, -eye)),
        np.column_stack((eye, np.full((n, n), name * fee))),
        np.concatenate((ones, risky * fee * ones)),
    ))
    limits = np.concatenate((current, -current, np.full(n, name * initial_capital),
                             [risky * initial_capital]))
    return LinearConstraint(matrix, -np.inf, limits)


def labels_from_weights(names, weights, current, exit_turnover):
    capital = 1.0 - float(FEE) * (np.sum(np.abs(weights - current)) + exit_turnover)
    labels = {}
    for sid, weight, previous in zip(names, weights, current, strict=True):
        direction = "buy" if weight > previous else "sell"
        flags = [label for label, active in (
            ("zero", abs(weight) <= TOLERANCE),
            ("hold", previous > 0 and abs(weight - previous) <= TOLERANCE),
            ("top_" + direction, abs(weight - float(NAME) * capital) <= TOLERANCE),
        ) if active]
        if len(flags) > 1:
            return {"status": "UNKNOWN", "security_id": sid, "reason": f"совпали признаки {flags}"}
        if (not flags or flags[0].startswith("top_")) and weight == previous:
            return {"status": "UNKNOWN", "security_id": sid, "reason": "направление не строгое"}
        labels[sid] = flags[0] if flags else direction
    return {
        "status": "HYPOTHESIS", "labels": labels,
        "risky_active": bool(abs(np.sum(weights) - float(RISKY) * capital) <= TOLERANCE),
        "capital_from_weights_hex": float(capital).hex(),
    }


def discover(case):
    names = case.names
    if len(case.pivots) != len(names) or min(case.pivots) <= 0:
        return {"status": "UNKNOWN", "search_calls": 0, "reason": "не доказана положительная ковариация"}
    if sum(case.current.values()) > 1 or min(case.current.values()) < 0:
        return {"status": "UNKNOWN", "search_calls": 0, "reason": "текущие доли вне допустимого диапазона"}

    n = len(names)
    current = np.asarray([float(case.current[sid]) for sid in names], dtype=np.float64)
    active = set(names)
    exit_turnover = float(sum(value for sid, value in case.current.items() if sid not in active))
    mean = np.asarray(case.law[1], dtype=np.float64)
    covariance = np.asarray(case.law[2], dtype=np.float64)
    fee_gradient = np.full(n, float(FEE))
    constraints = epigraph(current, exit_turnover)
    lower = np.concatenate((np.zeros(n), np.full(n, -np.inf)))
    x0 = np.concatenate((np.zeros(n), current))

    def objective(x):
        w, t = x[:n], x[n:]
        return OBJECTIVE_SCALE * (GAMMA / 2 * (w @ covariance @ w) - mean @ w + fee_gradient @ t)

    def gradient(x):
        return OBJECTIVE_SCALE * np.concatenate((GAMMA * (covariance @ x[:n]) - mean, fee_gradient))

    try:
        answer = minimize(objective, x0, method="SLSQP", jac=gradient,
                          bounds=Bounds(lower, np.inf), constraints=constraints,
                          options={"ftol": FTOL, "maxiter": MAXITER})
    except (ValueError, ArithmeticError, np.linalg.LinAlgError) as err:
        return {"status": "UNKNOWN", "search_calls": 1, "reason": f"численный поиск: {err}"}

    outcome = {
        "search_calls": 1,
        "solver_status": int(answer.status), "solver_success": bool(answer.success),
        "solver_message": str(answer.message), "iterations": int(answer.nit),
        "objective_scaled_hex": float(answer.fun).hex(),
        "weights_hex": {sid: float(value).hex() for sid, value in zip(names, answer.x[:n], strict=True)},
        "turnover_epigraph_hex": {sid: float(value).hex() for sid, value in zip(names, answer.x[n:], strict=True)},
    }
    if not np.isfinite(answer.x).all() or not np.isfinite(answer.fun):
        return outcome | {"status": "UNKNOWN", "reason": "нечисловая точка поиска"}
    violation = max(0.0, float(np.max(constraints.A @ answer.x - constraints.ub)), float(-np.min(answer.x[:n])))
    outcome["max_violation_hex"] = violation.hex()
    if violation > TOLERANCE:
        return outcome | {"status": "UNKNOWN", "reason": "приближенная точка вне предела линейной выполнимости"}
    return outcome | labels_from_weights(names, answer.x[:n], current, exit_turnover)
