"""Минимизация дисперсии при фиксированном отмеченном номинале."""

from fractions import Fraction
from math import gcd, lcm
from numbers import Integral

import numpy as np
from scipy.optimize import minimize
from threadpoolctl import threadpool_limits


FEASIBILITY_TOL = 1e-10
FIRST_ORDER_TOL = 5e-8


def _lot_count(quantity):
    if isinstance(quantity, bool) or not isinstance(quantity, Integral) or quantity < 0:
        raise ValueError("Лоты должны быть неотрицательными целыми числами")
    return int(quantity)


def _minimum_linear_cost(gradient, caps):
    """Минимум линейной функции на симплексе с верхними границами."""
    remaining = 1.0
    linear_cost = 0.0
    for index in np.argsort(gradient, kind="stable"):
        weight = min(caps[index], remaining)
        linear_cost += weight * gradient[index]
        remaining -= weight
        if remaining <= 0:
            break
    if remaining > FEASIBILITY_TOL:
        raise ValueError("Лимиты не позволяют достичь фиксированного номинала")
    return linear_cost


def _continuous_minimum(covariance, initial, caps):
    scale = float(np.abs(covariance).max())
    if scale == 0:
        return initial, scale
    symmetric = covariance / scale
    if np.linalg.eigvalsh(symmetric)[0] < -FEASIBILITY_TOL:
        raise ValueError("Ковариационная матрица должна быть положительно полуопределенной")
    if caps.sum() <= 1 + np.finfo(float).eps * len(caps):
        return initial, scale

    def objective(weights):
        gradient = symmetric @ weights
        return 0.5 * float(weights @ gradient), gradient

    active = caps > 0
    if not active.all():
        symmetric = symmetric[np.ix_(active, active)]
    sizes = np.ones(int(active.sum()))
    solution = minimize(
        objective,
        initial[active],
        jac=True,
        method="SLSQP",
        bounds=list(zip(np.zeros_like(sizes), caps[active], strict=True)),
        constraints={"type": "eq", "fun": lambda w: w.sum() - 1, "jac": lambda w: sizes},
        options={"ftol": 1e-14, "maxiter": 1000},
    )
    if not solution.success:
        raise RuntimeError(f"Дисперсию не удалось минимизировать: {solution.message}")
    weights = np.zeros_like(initial)
    weights[active] = solution.x
    return weights, scale


def _exact_shares(weights, marks, lot_caps, target):
    """Убрать численную невязку до округления лотов."""
    cap_values = [lots * mark for lots, mark in zip(lot_caps, marks, strict=True)]
    marked = [
        min(cap, max(Fraction(0), target * Fraction(str(weight))))
        for weight, cap in zip(weights, cap_values, strict=True)
    ]
    difference = target - sum(marked)
    for index in sorted(range(len(marked)), key=lambda index: -marked[index]):
        if not difference:
            break
        change = (
            min(difference, cap_values[index] - marked[index])
            if difference > 0 else max(difference, -marked[index])
        )
        marked[index] += change
        difference -= change
    if difference:
        raise RuntimeError("Номинал не совпал после устранения численной невязки")
    return [value / mark for value, mark in zip(marked, marks, strict=True)]


def _whole_lots(shares, marks, target, names):
    lots = [quantity // 1 for quantity in shares]
    spent = sum(quantity * mark for quantity, mark in zip(lots, marks, strict=True))
    remainders = [quantity - whole for quantity, whole in zip(shares, lots, strict=True)]
    room = target - spent
    available = [
        index for index, remainder in enumerate(remainders)
        if remainder > 0 and marks[index] <= room
    ]
    available.sort(key=lambda index: (-remainders[index], names[index]))
    if not available:
        return lots, spent

    denominator = lcm(*(marks[index].denominator for index in available))
    costs = [int(marks[index] * denominator) for index in available]
    unit = gcd(*costs)
    costs = [cost // unit for cost in costs]
    budget = min(sum(costs), room * denominator // unit)
    budget_mask = (1 << (budget + 1)) - 1
    reachable = [1] * (len(costs) + 1)
    for offset in range(len(costs) - 1, -1, -1):
        later = reachable[offset + 1]
        reachable[offset] = (later | (later << costs[offset])) & budget_mask

    # Ближайший номинал из округлений вверх на один лот
    remaining = reachable[0].bit_length() - 1
    for offset, index in enumerate(available):
        remainder = remaining - costs[offset]
        if remainder >= 0 and (reachable[offset + 1] >> remainder) & 1:
            lots[index] += 1
            spent += marks[index]
            remaining = remainder
    return lots, spent


def _candidate(covariance, initial, caps, marks, lot_caps, target, names):
    weights, scale = _continuous_minimum(covariance, initial, caps)
    if (
        not np.isfinite(weights).all()
        or abs(weights.sum() - 1) > FEASIBILITY_TOL
        or (weights < -FEASIBILITY_TOL).any()
        or (weights > caps + FEASIBILITY_TOL).any()
    ):
        raise RuntimeError("Непрерывное решение нарушает границы или фиксированный номинал")
    shares = _exact_shares(weights, marks, lot_caps, target)
    weights = np.array([float(quantity * mark / target) for quantity, mark in zip(shares, marks, strict=True)])
    product = covariance @ weights
    variance = float(weights @ product)
    # Разрыв линейной оценки по всей допустимой области проверяет условие первого порядка
    first_order_gap = variance - _minimum_linear_cost(product, caps)
    gap_tolerance = FIRST_ORDER_TOL * scale
    if abs(first_order_gap) > gap_tolerance:
        raise RuntimeError(f"Непрерывный минимум не подтвержден: разрыв {first_order_gap:.3g}")
    lots, marked_notional = _whole_lots(shares, marks, target, names)
    if marked_notional > target or any(lot > cap for lot, cap in zip(lots, lot_caps, strict=True)):
        raise RuntimeError("Округленные заявки нарушают бюджет или верхние лоты")
    return {
        "continuous_shares": [float(quantity) for quantity in shares],
        "lots": lots,
        "marked_notional": str(marked_notional),
        "unallocated_marked_notional": str(target - marked_notional),
        "variance": variance,
        "first_order_gap": max(0.0, first_order_gap),
        "first_order_gap_tolerance": gap_tolerance,
    }


def allocate(covariance, names, marks, original_lots, baseline_lots, *, compare_shrinkage=True):
    """Сравнить два распределения по выборочной ковариации и ее сжатию к диагонали.

    Ковариация берется с настройки. Все входные векторы и выходные лоты
    следуют порядку names. Денежные квитанции содержат точные дроби.
    """
    names = tuple(names)
    marks = [Fraction(str(mark)) for mark in marks]
    original = [_lot_count(quantity) for quantity in original_lots]
    baseline = [_lot_count(quantity) for quantity in baseline_lots]
    covariance = np.asarray(covariance, dtype=float)
    count = len(names)
    if (
        count == 0 or len(set(names)) != count
        or len(marks) != count or len(original) != count or len(baseline) != count
        or covariance.shape != (count, count)
        or not np.isfinite(covariance).all()
        or not np.array_equal(covariance, covariance.T)
        or any(mark <= 0 for mark in marks)
    ):
        raise ValueError("Ковариация и цены должны совпадать с порядком уникальных бумаг")
    if baseline != [3 * quantity // 4 for quantity in original]:
        raise ValueError("Исходный контроль должен содержать 75% лотов с округлением вниз")
    baseline_marked = [quantity * mark for quantity, mark in zip(baseline, marks, strict=True)]
    target = sum(baseline_marked)
    if target <= 0:
        raise ValueError("Отмеченный номинал контрольного пакета должен быть положительным")
    maximum = max(baseline_marked)
    lot_caps = [min(quantity, maximum // mark) for quantity, mark in zip(original, marks, strict=True)]
    caps = np.array([float(min(1, quantity * mark / target))
                     for quantity, mark in zip(lot_caps, marks, strict=True)])
    initial = np.array([float(value / target) for value in baseline_marked])
    with threadpool_limits(limits=1, user_api="blas"):
        solutions = {"sample_covariance": _candidate(covariance, initial, caps, marks, lot_caps, target, names)}
        if compare_shrinkage:
            shrunk = (covariance + np.diag(np.diag(covariance))) / 2
            solutions["shrunk_covariance"] = _candidate(shrunk, initial, caps, marks, lot_caps, target, names)
    return {
        "target_marked_notional": str(target),
        "maximum_name_marked_exposure": str(maximum),
        "lot_caps": dict(zip(names, lot_caps, strict=True)),
        **solutions,
    }
