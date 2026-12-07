"""Групповой пакет на текущем сигнале с проверкой полной книги M05."""

from decimal import ROUND_FLOOR
from decimal import Decimal as D
from fractions import Fraction as F

import numpy as np

from research.algorithm_growth.conditional_execution.holding_allocation_comparison.allocation import (
    _whole_lots,
)
from research.algorithm_growth.conditional_execution.holding_allocation_group_budget import (
    run as p10,
)


def decide(
    gate,
    context,
    profile,
    config,
    held,
    prices,
    nav,
    cash,
    fee,
    band,
    seed,
    native,
    use_group,
    policy_settings,
):
    """Вернуть сверяемые веса, заявки и аудит, используя только данные сигнала.

    Настройки: fraction, target_equity_cap, min_group_names, min_group_marked_usd,
    design_paths, independent_paths, encoding_tolerance.
    """
    native_weights, native_orders, native_audit = native
    settings = policy_settings
    fraction = F(str(settings["fraction"]))
    cap = D(str(settings["target_equity_cap"]))
    epsilon = D(str(settings["encoding_tolerance"]))
    min_names = int(settings["min_group_names"])
    min_marked = D(str(settings["min_group_marked_usd"]))
    design_paths = int(settings["design_paths"])
    independent_paths = int(settings["independent_paths"])
    if not (
        0 < fraction <= 1
        and 0 < cap <= 1
        and 0 < epsilon < D(".5")
        and min_names >= 1
        and min_marked > 0
        and design_paths == 768
        and independent_paths == 4096
        and config["selection_paths"] == design_paths
        and config["evaluation_paths"] == independent_paths
    ):
        raise ValueError("Некорректные настройки политики или числа сценариев")

    def fallback(reason):
        return (
            native_weights,
            native_orders,
            {
                **native_audit,
                "policy_status": "native_fallback",
                "policy_reason": reason,
            },
        )

    names, history, law, covariance, _, design, digest = context
    if native_audit.get("status") != "passed_design_and_independent_checks":
        return fallback("native_not_admitted")
    if len(design) != design_paths or nav <= 0 or cash < 0:
        return fallback("invalid_signal_state")
    buys = sorted(
        (key, D(qty), D(limit)) for key, qty, limit in native_orders if qty > 0
    )
    sales = [(key, D(qty), D(limit)) for key, qty, limit in native_orders if qty < 0]
    if not buys:
        return fallback("no_native_buys")
    ids = [key for key, _, _ in buys]
    if len(set(ids)) != len(ids) or len({key for key, _, _ in native_orders}) != len(
        native_orders
    ):
        return fallback("duplicate_order_names")
    if any(
        key not in names or key not in prices or prices[key] <= 0 or qty != int(qty)
        for key, qty, _ in buys
    ):
        return fallback("invalid_buy_inputs")
    marks = [D(prices[key]) for key in ids]
    limits = [limit for _, _, limit in buys]
    original = [int(qty) for _, qty, _ in buys]
    if any(limit * (1 + fee) < mark for mark, limit in zip(marks, limits, strict=True)):
        return fallback("invalid_buy_limit")
    total = sum((mark * qty for mark, qty in zip(marks, original, strict=True)), D(0))
    target = (total * D(fraction.numerator) / D(fraction.denominator)).quantize(
        D(".01"), rounding=ROUND_FLOOR
    )
    if target <= 0:
        return fallback("zero_baseline_budget")
    try:
        lots, marked = _whole_lots(
            [F(q) * fraction for q in original], list(map(F, marks)), F(target), ids
        )
        baseline = [int(q) for q in lots]
    except (AssertionError, ValueError, ArithmeticError, RuntimeError) as error:
        return fallback("baseline_rounding: " + str(error))
    if any(q < 0 or q > maximum for q, maximum in zip(baseline, original, strict=True)):
        return fallback("baseline_lot_cap")

    def checked(candidate):
        orders = sales + [
            (key, D(q), limit)
            for key, q, limit in zip(ids, candidate, limits, strict=True)
            if q
        ]
        reserve = sum((q * limit * (1 + fee) for _, q, limit in orders if q > 0), D(0))
        if reserve > cash:
            return None, "insufficient_settled_cash"
        positions = dict(held)
        for key, q, _ in orders:
            positions[key] = positions.get(key, D(0)) + q
        if any(q < 0 for q in positions.values()):
            return None, "negative_position"
        if any(q != int(q) for q in positions.values()):
            return None, "fractional_position_encoding"
        if any(key not in prices or prices[key] <= 0 for key in positions):
            return None, "missing_position_mark"
        weights = {
            key: (q + epsilon) * prices[key] / nav for key, q in positions.items() if q
        }
        if sum(weights.values(), D(0)) > cap:
            return None, "target_equity_cap"
        try:
            generated = gate.replay.nominal_orders(
                weights, prices, held, nav, cash, fee, band
            )
            independent = gate.replay.independent_orders(
                weights, prices, held, nav, cash, fee, band
            )
            if generated != orders or independent != tuple(orders):
                return None, "order_generators_mismatch"
            states = gate.projected(held, prices, nav, cash, orders, fee)
            design_stats = gate.assess(design, names, covariance, states, profile)
            if not gate.all_admissible(design_stats, profile, config, False):
                return None, "design_risk_failed"
            independent_stats = gate.independent_assess(
                names, history, law, covariance, states, profile, config, seed
            )
            if not gate.all_admissible(independent_stats, profile, config, True):
                return None, "independent_risk_failed"
        except (
            ArithmeticError,
            AssertionError,
            KeyError,
            ValueError,
            RuntimeError,
        ) as error:
            return None, "candidate_check: " + str(error)
        audit = {
            **native_audit,
            "status": "passed_design_and_independent_checks",
            "selection_draws_sha256": digest,
            "submitted_design_states": design_stats,
            "independent_candidate_before_fallback": independent_stats,
            "signal_positions": {key: str(q) for key, q in sorted(held.items())},
            "settled_cash_on_signal_usd": str(cash),
            "signal_nav_usd": str(nav),
            "signal_marks_usd": {
                key: prices[key] for key in sorted(set(held) | set(ids))
            },
            "two_order_generators_match": True,
            "policy_limit_reserve_usd": str(reserve),
        }
        return (weights, orders, audit), None

    result, reason = checked(baseline)
    if reason:
        return fallback("baseline_" + reason)
    result[2].update(
        policy_status="baseline",
        policy_reason="group_disabled" if not use_group else "group_pending",
        policy_budget_usd=str(target),
        policy_marked_usd=str(D(marked.numerator) / D(marked.denominator)),
    )
    if not use_group:
        return result
    maximum = max(
        (mark * q for mark, q in zip(marks, baseline, strict=True)), default=D(0)
    )
    caps = [
        min(q, int(maximum // mark)) for q, mark in zip(original, marks, strict=True)
    ]
    ranking = sorted(range(len(ids)), key=lambda i: (marks[i] * original[i], ids[i]))
    midpoint = len(ids) // 2
    groups = {
        p10.GROUPS[0]: ranking[:midpoint],
        p10.GROUPS[1]: ranking[midpoint:],
        "all": list(range(len(ids))),
    }
    budgets = {
        tag: sum((baseline[i] * marks[i] for i in cols), D(0))
        for tag, cols in groups.items()
    }
    if any(
        len(groups[tag]) < min_names or budgets[tag] < min_marked for tag in p10.GROUPS
    ):
        result[2]["policy_reason"] = "insufficient_group_names_or_budget"
        return result
    try:
        cols = [names.index(key) for key in ids]
        subset_law = law[:, cols]
        costs = [
            limit * (1 + fee) - mark for mark, limit in zip(marks, limits, strict=True)
        ]
        design_net = design[:, -1, :][:, cols] - np.array(
            [float(cost / mark) for cost, mark in zip(costs, marks, strict=True)]
        )
        cov = np.atleast_2d(np.cov(subset_law, rowvar=False, ddof=1))
        data = p10.Source(
            ids,
            marks,
            limits,
            costs,
            original,
            baseline,
            caps,
            nav,
            fee,
            subset_law,
            {},
            groups,
            budgets,
            {},
            {},
        )
        fitted = {
            tag: p10.group_mixtures(data, tag, cov, design_net) for tag in p10.GROUPS
        }
        alternative, receipt = p10.choose_pairs(data, fitted, cov, design_net)
        result[2]["policy_group_selection"] = receipt
        if alternative == baseline:
            result[2]["policy_reason"] = receipt["status"]
            return result
        checked_group, reason = checked(alternative)
        if reason:
            result[2]["policy_reason"] = "group_" + reason
            return result
        checked_group[2].update(
            policy_status="group",
            policy_reason="distinct_package",
            policy_budget_usd=str(target),
            policy_marked_usd=str(budgets["all"]),
            policy_group_selection=receipt,
        )
        return checked_group
    except (
        ArithmeticError,
        AssertionError,
        KeyError,
        ValueError,
        RuntimeError,
        np.linalg.LinAlgError,
    ) as error:
        result[2]["policy_reason"] = "group_solver: " + str(error)
        return result
