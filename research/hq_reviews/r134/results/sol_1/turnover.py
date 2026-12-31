"""Точная нижняя граница оборота при сохраненной суммарной доле акций"""

from fractions import Fraction
from itertools import accumulate
from math import isfinite
import warnings

from scipy.optimize import OptimizeWarning, linprog


ZERO = Fraction(0)
ONE = Fraction(1)
NAME = Fraction(1, 10)
STOCK = Fraction(4, 5)
FEE = Fraction(3, 10_000)
TOL = Fraction(1, 10_000_000_000)
LP_TOL = 1e-8


class Invalid(ValueError):
    def __init__(self, reason, status="STOP"):
        super().__init__(reason)
        self.status = status


def ratio(value):
    """Точное представление переданного числа float64 или дроби"""
    if value is None:
        raise Invalid("MISSING_VALUE", "UNKNOWN")
    if type(value) not in (int, float, Fraction) or (type(value) is float and not isfinite(value)):
        raise Invalid("INVALID_NUMBER")
    return Fraction(value)


def total(values):
    return sum(values, start=ZERO)


def minimum(c, e, q, *, eps=ZERO):
    """Аналитическая точка и достигающий вектор с точной арифметикой"""
    old = tuple(map(ratio, c))
    e, q, eps = map(ratio, (e, q, eps))
    n = len(old)
    d = e + total(old)
    if n > 16 or e < 0 or any(v < 0 for v in old) or d > 1 + TOL:
        raise Invalid("PREVIOUS_POSITIONS")
    if q < 0 or q > 1 or eps < 0 or eps > TOL:
        raise Invalid("INVALID_STOCK_WEIGHT_OR_TOLERANCE")
    if not eps and q > min(STOCK, n * NAME):
        raise Invalid("INFEASIBLE_STOCK_WEIGHT")

    def crossing(intercept, slope):
        return (intercept + slope) / (1 + FEE * slope)

    turnover = crossing(d, -q)
    for count, prefix in enumerate(accumulate(sorted(old), initial=ZERO)):
        cap_terms = n - count
        slope = q - 2 * cap_terms * NAME
        intercept = d - 2 * (prefix + cap_terms * eps)
        turnover = max(turnover, crossing(intercept, slope))
    capital = 1 - FEE * turnover
    stock = q * capital
    cap = NAME * capital + eps
    if not 0 <= turnover or capital <= 0:
        raise Invalid("WITNESS_CAPITAL")
    if stock > STOCK * capital + eps or stock > n * cap:
        raise Invalid("NUMERIC_CAPACITY_NOT_CERTIFIED" if eps else "INFEASIBLE_STOCK_WEIGHT")

    retained = tuple(min(v, cap) for v in old)
    overlap = min(stock, total(retained))
    remaining = stock
    weights = []
    for value in retained:
        weight = min(value, remaining)
        weights.append(weight)
        remaining -= weight
    for i, value in enumerate(weights):
        add = min(cap - value, remaining)
        weights[i] += add
        remaining -= add

    realized = e + total(abs(x - v) for x, v in zip(weights, old, strict=True))
    if remaining or realized != turnover or turnover != d + stock - 2 * overlap:
        raise Invalid("WITNESS_MISMATCH")
    return {"minimum": turnover, "capital": capital, "x": tuple(weights), "overlap": overlap}


def measure(order, ready):
    """Сверить сохраненную сделку и измерить запас на ее входящем состоянии"""
    required = ("nav", "x", "c", "e", "turnover", "fee")
    if any(order.get(key) is None for key in required):
        raise Invalid("MISSING_ORDER", "UNKNOWN")
    x = tuple(map(ratio, order["x"]))
    c = tuple(map(ratio, order["c"]))
    nav, e, observed_turnover, fee = (ratio(order[key]) for key in ("nav", "e", "turnover", "fee"))
    if nav <= 0 or len(x) != len(c) or any(t < 0 for t in x) or not 0 <= fee < 1:
        raise Invalid("INVALID_SAVED_ORDER")
    if not ready and x:
        raise Invalid("NONEMPTY_CASH_TARGET")
    before_fee = e + total(abs(t - v) for t, v in zip(x, c, strict=True))
    sales = e + total(max(v - t, ZERO) for t, v in zip(x, c, strict=True))
    turnover_error = abs(observed_turnover - before_fee)
    fee_error = abs(fee - FEE * before_fee)
    if turnover_error > TOL or fee_error > TOL:
        raise Invalid("SAVED_TURNOVER_OR_FEE")
    a = 1 - fee
    exposure = total(x)
    cap_error = max(ZERO, exposure - STOCK * a, max(x, default=ZERO) - NAME * a)
    if cap_error > TOL:
        raise Invalid("SAVED_WEIGHT_LIMIT")

    q = exposure / a
    bound = minimum(c, e, q, eps=TOL)["minimum"]
    excess = before_fee - bound
    if excess < -TOL:
        raise Invalid("SAVED_BELOW_BOUND")
    nominal_cap = min(STOCK, len(x) * NAME)
    q_excess = max(ZERO, q - nominal_cap)
    hard_difference = None if q_excess else minimum(c, e, q)["minimum"] - bound
    return {
        "turnover": before_fee, "sales": sales, "exit": e, "minimum": bound, "minimum_net_exit": bound - e,
        "excess": excess, "saving_usd": max(excess, ZERO) * FEE * nav, "fee_usd": fee * nav,
        "exit_usd": e * nav, "exit_fee_usd": e * FEE * nav,
        "q_excess": q_excess, "hard_difference": hard_difference, "cap_error": cap_error,
        "turnover_error": turnover_error, "fee_error": fee_error,
        "c": c, "e": e, "q": q,
    }


def independent_lp(c, e, q, *, eps=ZERO):
    """Самостоятельная проверка нескольких точек через x, u и A"""
    n = len(c)
    fee, cap, stock = map(float, (FEE, NAME, STOCK))
    e, q, eps = map(float, (e, q, eps))
    size = 2 * n + 1
    rows, rhs = [], []
    for i, previous in enumerate(c):
        for sign in (1, -1):
            row = [0.0] * size
            row[i], row[n + i] = sign, -1.0
            rows.append(row)
            rhs.append(sign * float(previous))
        row = [0.0] * size
        row[i], row[-1] = 1.0, -cap
        rows.append(row)
        rhs.append(eps)
    rows.append([1.0] * n + [0.0] * n + [-stock])
    rhs.append(eps)
    equality = [
        [1.0] * n + [0.0] * n + [-q],
        [0.0] * n + [fee] * n + [1.0],
    ]
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message=r"Unrecognized options detected:.*threads", category=OptimizeWarning)
        solved = linprog(
            [0.0] * n + [1.0] * n + [0.0],
            A_ub=rows, b_ub=rhs, A_eq=equality, b_eq=[0.0, 1.0 - fee * e],
            bounds=[(0, None)] * (2 * n) + [(0, 1)], method="highs",
            options={"threads": 1, "primal_feasibility_tolerance": 1e-10, "dual_feasibility_tolerance": 1e-10},
        )
    if not solved.success or not isfinite(solved.fun):
        raise Invalid("LP_STATUS_" + str(solved.status))
    return e + solved.fun
