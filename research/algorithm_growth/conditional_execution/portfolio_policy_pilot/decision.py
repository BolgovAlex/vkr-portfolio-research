"""Выбор заявок для одного сигнального состояния и горизонта удержания."""

from decimal import Decimal, localcontext
from fractions import Fraction
from numbers import Integral

import numpy as np

from tools.s09 import partial_fill_envelope as fill
from tools.s09.growth_preflight_policies import scenario_losses


LOSS_LIMIT = 0.1
BUY_PERCENTS = (0, 25, 50, 75, 100)


def _decimal(value):
    return Fraction(Decimal(str(value)))


def _money(value):
    with localcontext() as context:
        context.prec = len(str(abs(value.numerator))) + len(str(value.denominator))
        return format(Decimal(value.numerator) / Decimal(value.denominator), "f")


def _shares(value):
    if isinstance(value, bool) or not isinstance(value, Integral):
        raise ValueError("Акции должны быть заданы целым количеством")
    return int(value)


def _losses(returns, incoming, columns, signed, costs, patterns):
    favorable = costs < 0
    if not favorable.any():
        base, marginal, upper, _, masks, _ = scenario_losses(
            returns, incoming, columns, signed, costs
        )
        return base, marginal, upper, masks

    # Для выгодного лимита меняем координату исполнения с f на 1 - f
    base = -returns @ incoming
    marginal = -returns[:, columns] * signed
    upper, _ = fill.upper_envelope(
        base + marginal[:, favorable].sum(axis=1),
        np.where(favorable, -marginal, marginal),
        1 - costs[favorable].sum(),
        np.abs(costs),
    )
    masks = {
        key: fill.loss(base, marginal, 1, costs, pattern)
        for key, pattern in patterns.items()
    }
    return base, marginal, upper, masks


def _growth_delta(base, marginal, costs, mask, signed):
    # В каждой паре сохраняются рынок и исход продаж
    terminal_loss_by_order = marginal + costs
    sell_only_nav = 1 - (base + terminal_loss_by_order @ (mask & (signed < 0)))
    buy_delta_nav = -(terminal_loss_by_order @ (mask & (signed > 0)))
    terminal_nav = sell_only_nav + buy_delta_nav
    if (sell_only_nav <= 0).any() or (terminal_nav <= 0).any():
        return None

    # Разность логарифмов вблизи нуля чувствительна к вычитанию
    with np.errstate(over="ignore"):
        relative_delta = buy_delta_nav / sell_only_nav
    stable = np.isfinite(relative_delta) & (relative_delta > -0.5)
    log_delta = np.empty_like(relative_delta)
    log_delta[stable] = np.log1p(relative_delta[stable])
    log_delta[~stable] = np.log(terminal_nav[~stable]) - np.log(sell_only_nav[~stable])
    mean = float(log_delta.mean())
    return mean if np.isfinite(mean) else None


def _candidate(
    label, buy_percent, orders, returns, incoming, base_scale, columns_by_name,
    marks, nav, settled_cash, fee,
):
    buy_notional = sum((qty * limit for _, qty, limit in orders if qty > 0), Fraction(0))
    reserve = buy_notional * (1 + fee)
    turnover = sum((abs(qty) * limit for _, qty, limit in orders), Fraction(0))
    cash = {
        "settled_cash": _money(settled_cash),
        "purchase_notional_at_limits": _money(buy_notional),
        "purchase_fees_at_limits": _money(buy_notional * fee),
        "required_for_purchases": _money(reserve),
        "settled_cash_less_purchase_reserve": _money(settled_cash - reserve),
        "passes": buy_notional == 0 or reserve <= settled_cash,
    }
    columns = [columns_by_name[key] for key, _, _ in orders]
    weights = np.array([float(qty * marks[key] / nav) for key, qty, _ in orders])
    exact_costs = [
        (qty * (limit - marks[key]) + abs(qty) * limit * fee) / nav
        for key, qty, limit in orders
    ]
    max_cost = sum(cost for cost in exact_costs if cost > 0)
    patterns = {
        "all_fills": np.ones(len(orders), dtype=bool),
        "no_sales": weights > 0,
        "no_buys": weights < 0,
        "no_fills": np.zeros(len(orders), dtype=bool),
    }
    masks = {
        key: {"fill_mask": pattern.tolist(), "max_loss_fraction": None, "expected_log_delta": None}
        for key, pattern in patterns.items()
    }
    path_count = len(returns)
    allowed = path_count // 100
    risk = {
        "status": "indeterminate_transition_nav" if max_cost < 1 else "nonpositive_transition_nav",
        "loss_threshold": LOSS_LIMIT,
        "path_count": path_count,
        "allowed_exceedance_paths": allowed,
        "max_loss_fraction": None,
        "definite_exceedance_paths": None,
        "uncertain_paths": None,
        "exceedance_paths": None,
        "transition_nav_positive": max_cost < 1,
        "passes": False,
    }
    nominal = robust = None
    costs = np.array([float(cost) for cost in exact_costs])
    if risk["transition_nav_positive"] and 1 - costs[costs < 0].sum() > np.abs(costs).sum():
        base, marginal, upper, by_mask = _losses(
            returns, incoming, columns, weights, costs, patterns
        )
        # Максимум числителя после вычитания 10% от NAV проверяет строгое превышение
        increments = marginal + LOSS_LIMIT * costs
        residual = base - LOSS_LIMIT + np.maximum(increments, 0).sum(axis=1)
        scale = base_scale + np.abs(marginal).sum(axis=1) + LOSS_LIMIT * (1 + abs(costs).sum())
        tolerance = 8 * np.finfo(float).eps * (len(incoming) + len(orders) + 4)
        uncertainty = tolerance * np.maximum(1, scale)
        near = np.abs(residual) <= uncertainty
        definite = int(np.count_nonzero(residual > uncertainty))
        uncertain = int(np.count_nonzero(near))
        risk.update(
            status="evaluated",
            max_loss_fraction=float(upper.max()),
            definite_exceedance_paths=definite,
            uncertain_paths=uncertain,
            exceedance_paths=definite + uncertain,
            passes=definite + uncertain <= allowed,
        )
        for key, pattern in patterns.items():
            masks[key].update(
                max_loss_fraction=float(by_mask[key].max()),
                expected_log_delta=_growth_delta(base, marginal, costs, pattern, weights),
            )
        scores = [mask["expected_log_delta"] for mask in masks.values()]
        nominal = masks["all_fills"]["expected_log_delta"]
        if all(score is not None for score in scores):
            robust = min(scores)

    if buy_notional:
        action = "buy_and_sell" if patterns["no_buys"].any() else "buy_only"
    else:
        action = "sell_only" if orders else "hold"
    growth_passes = (
        robust is not None and nominal is not None and robust >= 0 and nominal > 0
        if buy_notional else None
    )
    return {
        "label": label,
        "action": action,
        "buy_fraction": buy_percent / 100,
        "orders": [[key, qty, _money(limit)] for key, qty, limit in orders],
        "turnover_at_limits": _money(turnover),
        "cash": cash,
        "risk": risk,
        "masks": masks,
        "nominal_score": nominal,
        "robust_score": robust,
        "growth_passes": growth_passes,
        "admissible": cash["passes"] and risk["passes"] and growth_passes is not False,
    }


def evaluate(terminal_returns, names, holdings, marks, orders, nav, settled_cash, fee_bps,
             known_unsold_excess):
    """Проверить масштаб заявок на равновесных путях доходности удержания.

    Цены заявок используются как граница цены исполнения. Денежные поля
    результата хранятся десятичными строками, чтобы сохранить точность.
    """
    nav, settled_cash, fee = _decimal(nav), _decimal(settled_cash), _decimal(fee_bps) / 10000
    if nav <= 0 or fee < 0:
        raise ValueError("NAV должен быть положительным, комиссия неотрицательной")

    names = [int(name) if isinstance(name, Integral) else name for name in names]
    returns = np.asarray(terminal_returns, dtype=float)
    if returns.ndim != 2 or not len(returns) or returns.shape[1] != len(names):
        raise ValueError("Нужна непустая матрица траекторий с колонками names")
    if len(set(names)) != len(names) or not all(isinstance(name, (str, int)) for name in names):
        raise ValueError("Идентификаторы колонок должны быть уникальными строками или числами")
    if not np.isfinite(returns).all() or (returns < -1).any():
        raise ValueError("Доходности должны быть конечными и не ниже -100%")

    positions = {key: _shares(qty) for key, qty in holdings.items()}
    if any(qty < 0 for qty in positions.values()):
        raise ValueError("Сигнальные позиции должны быть длинными")
    batch = []
    sales = {}
    for key, qty, limit in orders:
        key = int(key) if isinstance(key, Integral) else key
        quantity, limit = _shares(qty), _decimal(limit)
        if quantity == 0 or limit <= 0:
            raise ValueError("В заявке нужны ненулевой объем и положительный лимит")
        batch.append((key, quantity, limit))
        if quantity < 0:
            sales[key] = sales.get(key, 0) - quantity
    if any(qty > positions.get(key, 0) for key, qty in sales.items()):
        raise ValueError("Совокупный объем продаж превышает позицию")

    members = {key for key, qty in positions.items() if qty} | {key for key, _, _ in batch}
    if not members.issubset(names) or not members.issubset(marks):
        raise ValueError("Для каждой позиции и заявки нужны траектории и сигнальная цена")
    marks = {key: _decimal(marks[key]) for key in members}
    if any(mark <= 0 for mark in marks.values()):
        raise ValueError("Сигнальные цены должны быть положительными")
    active_columns = [column for column, name in enumerate(names) if name in members]
    active_names = [names[column] for column in active_columns]
    columns_by_name = {name: column for column, name in enumerate(active_names)}
    incoming = np.array([float(positions.get(name, 0) * marks[name] / nav) for name in active_names])
    returns = returns[:, active_columns]
    base_scale = np.abs(returns) @ incoming

    candidates = []
    for percent in BUY_PERCENTS:
        scaled = []
        for key, qty, limit in batch:
            quantity = qty if qty < 0 else qty * percent // 100
            if quantity:
                scaled.append((key, quantity, limit))
        candidates.append(_candidate(
            f"buy_{percent}_pct", percent, scaled, returns, incoming, base_scale,
            columns_by_name, marks, nav, settled_cash, fee,
        ))
    hold = _candidate(
        "hold", 0, [], returns, incoming, base_scale, columns_by_name, marks,
        nav, settled_cash, fee,
    )
    original = candidates[-1]
    candidates.append(hold)

    if not known_unsold_excess:
        selected = original
        status = "unchanged_no_known_unsold_excess"
        reason = "original_package_retained_without_new_admission"
    else:
        purchases = [
            row for row in candidates if row["growth_passes"] and row["admissible"]
        ]
        if purchases:
            selected = max(
                purchases,
                key=lambda row: (
                    row["robust_score"], row["nominal_score"], -_decimal(row["turnover_at_limits"])
                ),
            )
            reason = "best_admissible_purchase"
        elif candidates[0]["admissible"] and candidates[0]["orders"]:
            selected = candidates[0]
            reason = "sell_only_fallback"
        elif hold["admissible"]:
            selected = hold
            reason = "hold_fallback"
        else:
            selected = None
            reason = "no_candidate_passed_gates"
        status = "selected" if selected is not None else "no_admissible_action"
    return {
        "status": status,
        "reason": reason,
        "known_unsold_excess": bool(known_unsold_excess),
        "selected": selected,
        "candidates": candidates,
    }
