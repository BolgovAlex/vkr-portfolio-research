"""Диагностика фронтира номинала без изменения исполняемого пакета."""

from decimal import Decimal as D
from fractions import Fraction as F

import numpy as np
from threadpoolctl import threadpool_limits

from research.algorithm_growth.conditional_execution.holding_allocation_group_budget import (
    run as p10,
)

MAX_NAMES = 128
MAX_TARGET_CENTS = 2_000_000
MAX_VECTORS = 200_000
MAX_NODE_VISITS = 2_000_000
MAX_SUPPORT_SHIFTS = 10_000
MIN_VARIANCE_IMPROVEMENT = 1e-15


def group_mixtures(data, tag, full_covariance, design_net):
    return {"status": "deferred_to_joint_search"}


def _cents(value, positive=True):
    value = D(value) * 100
    if value != int(value) or (positive and value <= 0):
        raise ValueError("Номинал не выражен целыми центами")
    return int(value)


def supports(prices, caps, target):
    suffix = [0] * (len(prices) + 1)
    suffix[-1] = 1
    mask = (1 << (target + 1)) - 1
    for i in range(len(prices) - 1, -1, -1):
        value = 0
        for q in range(min(caps[i], target // prices[i]) + 1):
            value |= suffix[i + 1] << (q * prices[i])
        suffix[i] = value & mask
    return suffix


class SearchLimit(Exception):
    pass


@threadpool_limits.wrap(limits=1)
def choose_pairs(data, fitted, covariance, design_net, *, cash_limit=None):
    """Перечислить допустимые номиналы и вернуть исходный пакет и отчет."""
    n = len(data.names)
    base = [int(q) for q in data.baseline]
    cash = data.nav if cash_limit is None else D(cash_limit)
    if not 0 <= cash <= data.nav or len(set(data.names)) != n:
        raise ValueError("Некорректная касса или повтор идентификатора")
    small, large = p10.GROUPS
    groups = data.groups
    if sorted(groups[small] + groups[large]) != list(range(n)) or list(
        groups["all"]
    ) != list(range(n)):
        raise ValueError("Группы должны непересекающимся образом покрывать покупки")
    ids = sorted(range(n), key=data.names.__getitem__)
    prices = [_cents(data.marks[i]) for i in ids]
    caps = [int(data.lot_caps[i]) for i in ids]
    target = _cents(data.budgets["all"])
    b1 = sum(base[i] * _cents(data.marks[i]) for i in groups[small])
    b2 = sum(base[i] * _cents(data.marks[i]) for i in groups[large])
    if (
        b1 + b2 != target
        or b1 != _cents(data.budgets[small], False)
        or b2 != _cents(data.budgets[large], False)
        or any(q < 0 or q > int(c) for q, c in zip(base, data.lot_caps, strict=True))
    ):
        raise ValueError("Контроль не соответствует бюджетам или потолкам")
    allowance = target * 2 // 100
    min_total = target - allowance
    small_set = set(groups[small])
    is_small = [i in small_set for i in ids]
    reserve_per_lot = [D(data.limits[i]) * (1 + data.fee) for i in ids]
    base_sorted = tuple(base[i] for i in ids)
    shifts = sum(
        min(cap, target // price) + 1 for price, cap in zip(prices, caps, strict=True)
    )
    receipt = {
        "status": None,
        "complete": False,
        "diagnostic_only": True,
        "total_budget_cents": target,
        "allowance_cents": allowance,
        "baseline_group_budgets_cents": {small: b1, large: b2},
        "cash_limit_usd": str(cash),
        "design_paths": len(design_net),
        "support_shifts": shifts,
        "visited_nodes": 0,
        "enumerated_vectors": 0,
        "cash_rejected": 0,
        "cash_feasible_vectors": 0,
        "distinct_total_levels": 0,
        "duplicate_level_vectors": 0,
        "controls": 0,
        "alternatives": 0,
        "variance_rejected": 0,
        "group_growth_rejected": 0,
        "admissible_alternatives": 0,
        "selected_lots": base,
        "selected": None,
    }

    def finish(status):
        receipt["status"] = status
        return base, receipt

    if n > MAX_NAMES:
        return finish("name_limit")
    if target > MAX_TARGET_CENTS:
        return finish("target_limit")
    if shifts > MAX_SUPPORT_SHIFTS:
        return finish("support_work_limit")
    covariance = np.asarray(covariance, dtype=float)
    design_net = np.asarray(design_net, dtype=float)
    if covariance.shape != (n, n) or design_net.ndim != 2 or design_net.shape[1] != n:
        raise ValueError("Размерности ковариации или design paths не совпали")
    suffix = supports(prices, caps, target)
    levels = {}
    geometric_levels = set()
    path = [0] * n
    group_lo = (max(0, b1 - allowance), max(0, b2 - allowance))
    group_hi = (b1 + allowance, b2 + allowance)

    def visit(index, remaining, s1, s2, reserve):
        if receipt["visited_nodes"] >= MAX_NODE_VISITS:
            raise SearchLimit("node_limit")
        receipt["visited_nodes"] += 1
        if s1 > group_hi[0] or s2 > group_hi[1]:
            return
        if index == n:
            if remaining or s1 < group_lo[0] or s2 < group_lo[1]:
                return
            if receipt["enumerated_vectors"] >= MAX_VECTORS:
                raise SearchLimit("vector_limit")
            receipt["enumerated_vectors"] += 1
            geometric_levels.add(s1 + s2)
            if reserve > cash:
                receipt["cash_rejected"] += 1
                return
            receipt["cash_feasible_vectors"] += 1
            total = s1 + s2
            vector = tuple(path)
            distance = sum(
                abs(q - b) * p
                for q, b, p in zip(vector, base_sorted, prices, strict=True)
            )
            bucket = levels.setdefault(total, {"vectors": [], "control": None})
            bucket["vectors"].append(vector)
            rank = (distance, vector)
            if bucket["control"] is None or rank < bucket["control"][0]:
                bucket["control"] = (rank, vector)
            return
        price = prices[index]
        for q in range(min(caps[index], remaining // price) + 1):
            rest = remaining - q * price
            if (suffix[index + 1] >> rest) & 1:
                path[index] = q
                v = q * price
                visit(
                    index + 1,
                    rest,
                    s1 + (v if is_small[index] else 0),
                    s2 + (0 if is_small[index] else v),
                    reserve + q * reserve_per_lot[index],
                )

    try:
        for total in range(min_total, target + 1):
            if (suffix[0] >> total) & 1:
                visit(0, total, 0, 0, D(0))
    except SearchLimit as exc:
        return finish(str(exc))

    receipt["geometric_total_levels"] = len(geometric_levels)
    receipt["geometric_duplicate_level_vectors"] = receipt["enumerated_vectors"] - len(
        geometric_levels
    )
    receipt["distinct_total_levels"] = len(levels)
    receipt["duplicate_level_vectors"] = receipt["cash_feasible_vectors"] - len(levels)
    receipt["controls"] = len(levels)
    best = None
    for total, bucket in levels.items():
        control = bucket["control"][1]
        q0 = [0] * n
        for i, q in zip(ids, control, strict=True):
            q0[i] = q
        weights = np.array(
            [
                float(F(q * mark) / F(D(total) / 100))
                for q, mark in zip(q0, data.marks, strict=True)
            ]
        )
        control_variance = float(weights @ covariance @ weights)
        designs = {}
        for tag in p10.MASKS:
            cols = groups[tag]
            returns = design_net[:, cols]
            wealth = 1 + returns @ np.array(
                [float(F(q0[i] * data.marks[i]) / F(data.nav)) for i in cols]
            )
            if not np.isfinite(wealth).all() or (wealth <= 0).any():
                raise ValueError("Некорректное богатство контроля")
            designs[tag] = (cols, returns, wealth)
        for vector in bucket["vectors"]:
            if vector == control:
                continue
            receipt["alternatives"] += 1
            lots = [0] * n
            for i, q in zip(ids, vector, strict=True):
                lots[i] = q
            w = np.array(
                [
                    float(F(q * mark) / F(D(total) / 100))
                    for q, mark in zip(lots, data.marks, strict=True)
                ]
            )
            variance = float(w @ covariance @ w)
            if (
                not np.isfinite(variance)
                or not variance < control_variance - MIN_VARIANCE_IMPROVEMENT
            ):
                receipt["variance_rejected"] += 1
                continue
            gaps = {}
            for tag, (cols, returns, wealth) in designs.items():
                change = np.array(
                    [
                        float(F((lots[i] - q0[i]) * data.marks[i]) / F(data.nav))
                        for i in cols
                    ]
                )
                value = p10.p2_solver._design_delta(change, returns, wealth)
                gaps[tag] = (
                    None if value is None or not np.isfinite(value) else float(value)
                )
            if any(value is None or value < 0 for value in gaps.values()):
                receipt["group_growth_rejected"] += 1
                continue
            receipt["admissible_alternatives"] += 1
            improvement = (control_variance - variance) / control_variance
            rank = (-improvement, -total, vector)
            if best is None or rank < best[0]:
                best = (
                    rank,
                    total,
                    lots,
                    q0,
                    variance,
                    control_variance,
                    gaps,
                    bucket["control"][0][0],
                )
    receipt["complete"] = True
    if best is None:
        return finish("no_admissible_alternative")
    rank, total, lots, q0, variance, control_variance, gaps, distance = best

    def describe(package):
        group_cents = {
            tag: sum(package[i] * _cents(data.marks[i]) for i in groups[tag])
            for tag in p10.GROUPS
        }
        reserve = sum(
            (
                D(q) * limit * (1 + data.fee)
                for q, limit in zip(package, data.limits, strict=True)
            ),
            D(0),
        )
        return {
            "lots": package,
            "group_cents": group_cents,
            "total_cents": sum(group_cents.values()),
            "budget_loss_cents": target - total,
            "reserve_usd": str(reserve),
            "cash_ok": reserve <= cash,
            "group_bounds_ok": abs(group_cents[small] - b1) <= allowance
            and abs(group_cents[large] - b2) <= allowance,
            "total_bounds_ok": min_total <= sum(group_cents.values()) <= target,
            "caps_ok": all(
                0 <= q <= cap for q, cap in zip(package, data.lot_caps, strict=True)
            ),
        }

    receipt["selected"] = {
        "alternative": describe(lots),
        "control": describe(q0),
        "control_distance_cents": distance,
        "variance": variance,
        "control_variance": control_variance,
        "relative_variance_reduction": -rank[0],
        "design_mean_log_gaps": gaps,
        "variance_check": variance < control_variance - MIN_VARIANCE_IMPROVEMENT,
        "group_growth_check": all(v is not None and v >= 0 for v in gaps.values()),
    }
    return finish("diagnostic_candidate")
