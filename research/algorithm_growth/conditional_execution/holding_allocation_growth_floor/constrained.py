"""Минимизация дисперсии с нижней границей настроечного лог-роста."""

from fractions import Fraction

import numpy as np
from scipy.optimize import minimize
from threadpoolctl import threadpool_limits

from research.algorithm_growth.conditional_execution.holding_allocation_comparison.allocation import (
    FEASIBILITY_TOL,
    FIRST_ORDER_TOL,
    _exact_shares,
    _lot_count,
    _minimum_linear_cost,
    _whole_lots,
)


SLSQP_FTOL = 1e-14
SLSQP_MAXITER = 1000
GROWTH_FEASIBILITY_TOL = 1e-12
GROWTH_REPAIR_STEPS = 48
MAXIMUM_RELATIVE_MARKED_GAP = Fraction(1, 1000)
MIXTURES = (1.0, 0.75, 0.5, 0.25, 0.0)


def _paired_logs(change, wealth, baseline_wealth):
    relative_change = change / baseline_wealth
    logs = np.log(wealth) - np.log(baseline_wealth)
    close = np.abs(relative_change) < 0.5
    logs[close] = np.log1p(relative_change[close])
    return logs


def _design_delta(weight_change, scenarios, baseline_wealth):
    change = scenarios @ weight_change
    wealth = baseline_wealth + change
    if not np.isfinite(wealth).all() or (wealth <= 0).any():
        return None
    return float(_paired_logs(change, wealth, baseline_wealth).mean())


def _continuous(covariance, initial, caps, marks, lot_caps, target, scenarios, baseline_wealth):
    scale = float(np.abs(covariance).max())
    symmetric = covariance / scale if scale else covariance
    minimum_eigenvalue = float(np.linalg.eigvalsh(symmetric)[0])
    if minimum_eigenvalue < -FEASIBILITY_TOL:
        raise ValueError("Ковариационная матрица должна быть положительно полуопределенной")
    if scale == 0 or sum(q * m for q, m in zip(lot_caps, marks, strict=True)) == target:
        variance = float(initial @ covariance @ initial)
        return initial, {
            "iterations": 0, "solver_status": "baseline_is_optimal", "solver_success": True,
            "variance": variance, "design_growth_gap": 0.0,
            "design_growth_gap_before_repair": 0.0, "growth_repair_fraction": 1.0,
            "first_order_gap": 0.0, "first_order_gap_tolerance": 2 * scale * FIRST_ORDER_TOL,
            "variance_lower_bound": variance, "growth_multiplier": 0.0,
            "weight_sum_residual": float(initial.sum() - 1), "maximum_bound_violation": 0.0,
        }

    active = caps > 0
    matrix = symmetric[np.ix_(active, active)]
    active_scenarios = scenarios[:, active]
    start = initial[active]
    upper = caps[active]
    ones = np.ones_like(start)
    growth_scale = max(float(np.abs(active_scenarios).max()), 1e-8)
    cut = np.minimum(baseline_wealth / 2, np.finfo(float).eps)

    def objective(weights):
        gradient = matrix @ weights
        return 0.5 * float(weights @ gradient), gradient

    def growth_terms(weights):
        change = active_scenarios @ (weights - start)
        wealth = baseline_wealth + change
        # Касательная ниже cut дает гладкое продолжение при пробных шагах SLSQP
        safe_wealth = np.maximum(wealth, cut)
        clipped_change = np.maximum(change, cut - baseline_wealth)
        logs = _paired_logs(clipped_change, safe_wealth, baseline_wealth)
        logs += (wealth - safe_wealth) / safe_wealth
        return float(logs.mean() / growth_scale), 1 / (len(wealth) * growth_scale * safe_wealth)

    solution = minimize(
        objective,
        start,
        jac=True,
        method="SLSQP",
        bounds=list(zip(np.zeros_like(start), upper, strict=True)),
        constraints=[
            {"type": "eq", "fun": lambda w: w.sum() - 1, "jac": lambda w: ones},
            {"type": "ineq", "fun": lambda w: growth_terms(w)[0],
             "jac": lambda w: growth_terms(w)[1] @ active_scenarios},
        ],
        options={"ftol": SLSQP_FTOL, "maxiter": SLSQP_MAXITER},
    )
    weight_sum_residual = float(solution.x.sum() - 1)
    bound_violation = max(0.0, float(-solution.x.min()), float((solution.x - upper).max()))
    if (
        not np.isfinite(solution.x).all()
        or abs(weight_sum_residual) > FEASIBILITY_TOL
        or bound_violation > FEASIBILITY_TOL
    ):
        raise RuntimeError(f"Непрерывное решение нарушает номинал или лимиты: {solution.message}")

    weights = np.zeros_like(initial)
    weights[active] = solution.x

    def exact_weights(candidate):
        shares = _exact_shares(candidate, marks, lot_caps, target)
        return np.array([float(q * mark / target) for q, mark in zip(shares, marks, strict=True)])

    weights = exact_weights(weights)
    growth_gap = _design_delta(weights - initial, scenarios, baseline_wealth)
    gap_before_repair = growth_gap
    growth_repair_fraction = 1.0
    if growth_gap is None or growth_gap < -GROWTH_FEASIBILITY_TOL:
        # На отрезке от контроля допустимые точки образуют интервал по вогнутости роста
        direction = weights - initial
        rejected = 1.0
        weights, growth_gap, growth_repair_fraction = initial, 0.0, 0.0
        for _ in range(GROWTH_REPAIR_STEPS):
            fraction = (growth_repair_fraction + rejected) / 2
            candidate = exact_weights(initial + fraction * direction)
            candidate_gap = _design_delta(candidate - initial, scenarios, baseline_wealth)
            if candidate_gap is not None and candidate_gap >= 0:
                weights, growth_gap, growth_repair_fraction = candidate, candidate_gap, fraction
            else:
                rejected = fraction

    change = active_scenarios @ (weights[active] - start)
    wealth = baseline_wealth + change
    if not hasattr(solution, "multipliers"):
        raise RuntimeError("Для проверки разрыва нужна версия SciPy SLSQP с множителями")

    # SLSQP использует задачу min (w' Σ w)/(2*scale) и ограничение gap/growth_scale >= 0
    multiplier = float(solution.multipliers[1])
    if not np.isfinite(multiplier):
        raise RuntimeError("Множитель ограничения роста не является конечным")
    multiplier = max(0.0, multiplier)
    objective_value, objective_gradient = objective(weights[active])
    growth_gradient = (1 / (len(wealth) * growth_scale * wealth)) @ active_scenarios
    # Вычитание общей константы не меняет разрыв на симплексе и уменьшает потерю точности
    lagrangian_gradient = (objective_gradient - objective_gradient[0]
                           - multiplier * (growth_gradient - growth_gradient[0]))
    linear_gap = float(lagrangian_gradient @ weights[active] - _minimum_linear_cost(lagrangian_gradient, upper))
    # При погрешности PSD отрицательная кривизна ограничена ||v-w||² <= 2
    # Увеличиваем разрыв при отрицательной численной невязке, сохраняя нижнюю оценку
    gap = max(0.0, linear_gap) + multiplier * max(0.0, growth_gap) / growth_scale + max(0.0, -minimum_eigenvalue)
    gap_tolerance = 2 * scale * FIRST_ORDER_TOL
    if not np.isfinite(linear_gap) or not np.isfinite(gap) or gap > FIRST_ORDER_TOL:
        raise RuntimeError(f"Непрерывный минимум не подтвержден: разрыв {2 * scale * gap:.3g}, {solution.message}")

    variance = 2 * scale * objective_value
    first_order_gap = 2 * scale * gap
    return weights, {
        "iterations": int(solution.nit), "solver_status": str(solution.message),
        "solver_success": bool(solution.success), "variance": variance, "design_growth_gap": growth_gap,
        "design_growth_gap_before_repair": gap_before_repair, "growth_repair_fraction": growth_repair_fraction,
        "first_order_gap": first_order_gap, "first_order_gap_tolerance": gap_tolerance,
        "variance_lower_bound": variance - first_order_gap,
        "growth_multiplier": 2 * scale * multiplier / growth_scale,
        "weight_sum_residual": weight_sum_residual, "maximum_bound_violation": bound_violation,
    }


def _round(weights, initial, covariance, scenarios, baseline_wealth, baseline_growth,
           names, marks, lot_caps, baseline, target):
    candidates = []
    baseline_marked = [quantity * mark for quantity, mark in zip(baseline, marks, strict=True)]
    for fraction in MIXTURES:
        if fraction:
            mixture = fraction * weights + (1 - fraction) * initial
            shares = _exact_shares(mixture, marks, lot_caps, target)
            lots, spent = _whole_lots(shares, marks, target, names)
        else:
            lots, spent = baseline, target
        marked = [quantity * mark for quantity, mark in zip(lots, marks, strict=True)]
        marked_gap = target - spent
        within_caps = all(0 <= lot <= cap for lot, cap in zip(lots, lot_caps, strict=True))
        within_budget = 0 <= marked_gap <= MAXIMUM_RELATIVE_MARKED_GAP * target
        actual_weights = np.array([float(value / target) for value in marked])
        actual_change = np.array([float((value - control) / target)
                                  for value, control in zip(marked, baseline_marked, strict=True)])
        growth_gap = _design_delta(actual_change, scenarios, baseline_wealth)
        growth_gap_at_target = None
        if spent > 0:
            normalized_change = np.array([float(value / spent - control / target)
                                          for value, control in zip(marked, baseline_marked, strict=True)])
            growth_gap_at_target = _design_delta(normalized_change, scenarios, baseline_wealth)
        meets_floor = growth_gap is not None and growth_gap >= 0
        candidates.append({
            "mix_fraction": fraction, "lots": lots, "distinct_from_baseline": lots != baseline,
            "marked_notional": str(spent), "unallocated_marked_notional": str(marked_gap),
            "relative_marked_gap": float(marked_gap / target), "within_caps": within_caps,
            "within_marked_budget": within_budget, "meets_growth_floor": meets_floor,
            "design_log_growth": None if growth_gap is None else baseline_growth + growth_gap,
            "design_growth_gap": growth_gap,
            "design_log_growth_at_target": (None if growth_gap_at_target is None
                                            else baseline_growth + growth_gap_at_target),
            "design_growth_gap_at_target": growth_gap_at_target,
            "variance": float(actual_weights @ covariance @ actual_weights),
            "feasible": within_caps and within_budget and meets_floor,
        })
    feasible = [candidate for candidate in candidates if candidate["feasible"]]
    chosen = min(feasible, key=lambda row: (row["variance"], -row["design_growth_gap"], row["mix_fraction"]))
    if chosen["distinct_from_baseline"]:
        status = "distinct_package"
    elif any(candidate["distinct_from_baseline"] for candidate in feasible):
        status = "baseline_selected"
    else:
        status = "no_distinct_feasible_package"
    return chosen["lots"], status, {"selected_mix_fraction": chosen["mix_fraction"], "candidates": candidates}


def allocate(covariance, design_net_returns, nav, names, marks, original_lots, baseline_lots):
    """Распределить лоты с прежними лимитами и нижней границей роста контрольного пакета.

    Столбцы доходностей и векторы лотов следуют порядку names. Строка доходностей
    задает один настроечный сценарий на доллар сигнальной оценки за вычетом
    переходной стоимости. Денежные квитанции содержат точные дроби.
    """
    names = tuple(names)
    marks = [Fraction(str(mark)) for mark in marks]
    nav = Fraction(str(nav))
    original = [_lot_count(quantity) for quantity in original_lots]
    baseline = [_lot_count(quantity) for quantity in baseline_lots]
    covariance = np.asarray(covariance, dtype=float)
    design = np.asarray(design_net_returns, dtype=float)
    count = len(names)
    if (
        count == 0 or len(set(names)) != count
        or len(marks) != count or len(original) != count or len(baseline) != count
        or covariance.shape != (count, count) or not np.isfinite(covariance).all()
        or not np.array_equal(covariance, covariance.T)
        or design.ndim != 2 or design.shape[1] != count or len(design) == 0
        or not np.isfinite(design).all() or any(mark <= 0 for mark in marks) or nav <= 0
    ):
        raise ValueError("Входы должны быть конечны и совпадать с порядком уникальных бумаг, NAV и цены положительны")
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
    scenarios = design * float(target / nav)

    with threadpool_limits(limits=1, user_api="blas"):
        baseline_increments = scenarios @ initial
        baseline_wealth = 1 + baseline_increments
        if not np.isfinite(baseline_wealth).all() or (baseline_wealth <= 0).any():
            raise ValueError("В настроечном сценарии итоговый капитал контроля неположителен или неконечен")
        baseline_growth = float(np.log1p(baseline_increments).mean())
        weights, continuous = _continuous(
            covariance, initial, caps, marks, lot_caps, target, scenarios, baseline_wealth,
        )
        lots, status, rounding = _round(
            weights, initial, covariance, scenarios, baseline_wealth, baseline_growth,
            names, marks, lot_caps, baseline, target,
        )
    continuous["weights"] = weights.tolist()
    continuous["design_log_growth"] = baseline_growth + continuous["design_growth_gap"]
    return {
        "lots": lots, "status": status, "nav": str(nav), "target_marked_notional": str(target),
        "maximum_name_marked_exposure": str(maximum), "lot_caps": dict(zip(names, lot_caps, strict=True)),
        "maximum_relative_marked_gap": str(MAXIMUM_RELATIVE_MARKED_GAP),
        "baseline_design_log_growth": baseline_growth, "continuous": continuous, "rounding": rounding,
    }
