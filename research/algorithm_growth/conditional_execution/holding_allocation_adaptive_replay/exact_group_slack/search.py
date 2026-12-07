"""Точный поиск при общем бюджете покупок и ограниченном переносе групп."""

from decimal import Decimal as D
from fractions import Fraction as F

import numpy as np
from threadpoolctl import threadpool_limits

from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.exact_search import (
    search as exact,
)
from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.feasibility.run import (
    supports,
)
from research.algorithm_growth.conditional_execution.holding_allocation_group_budget import (
    run as p10,
)

MAX_NAMES = 128
MAX_TARGET_CENTS = 2_000_000
MAX_VECTORS = 200_000
MAX_NODE_VISITS = 2_000_000
MAX_SUPPORT_SHIFTS = 10_000
CHUNK = 256
BOUNDARY = 1e-14
MIN_VARIANCE_IMPROVEMENT = 1e-15
PERCENTAGES = (0, 1, 2, 5, 10, 100)
SELECTED_PERCENT = 2


def group_mixtures(data, tag, full_covariance, design_net):
    """Заглушка для интерфейса P10: поиск выполняется по общему бюджету."""
    return {"status": "deferred_to_joint_search"}


def _cents(value, *, positive=True):
    scaled = D(value) * 100
    if scaled != int(scaled) or (positive and scaled <= 0):
        raise ValueError("Номинал не выражен целыми центами")
    return int(scaled)


class SearchLimit(Exception):
    pass


def _vectors(prices, caps, target, suffix, stats):
    path = [0] * len(prices)

    def visit(index, remaining):
        stats["visited_nodes"] += 1
        if stats["visited_nodes"] > MAX_NODE_VISITS:
            raise SearchLimit("node_limit")
        if index == len(prices):
            if remaining == 0:
                yield tuple(path)
            return
        for quantity in range(min(caps[index], remaining // prices[index]) + 1):
            rest = remaining - quantity * prices[index]
            if (suffix[index + 1] >> rest) & 1:
                path[index] = quantity
                yield from visit(index + 1, rest)

    yield from visit(0, target)


@threadpool_limits.wrap(limits=1)
def choose_pairs(data, fitted, covariance, design_net, *, cash_limit=None):
    """Вернуть лучший пакет при 2%, либо исходный пакет с причиной.

    Другие пороги - только описательная диагностика, оценка M05 не вызывается.
    """
    cash_limit = data.nav if cash_limit is None else D(cash_limit)
    if not 0 <= cash_limit <= data.nav:
        raise ValueError("Расчетная касса должна быть от нуля до NAV")
    n = len(data.names)
    if len(set(data.names)) != n:
        raise ValueError("Повтор идентификатора")
    tags = p10.GROUPS
    small, large = tags
    original_small = list(data.groups[small])
    original_large = list(data.groups[large])
    if sorted(original_small + original_large) != list(range(n)) or set(
        original_small
    ) & set(original_large):
        raise ValueError("Группы должны непересекающимся образом покрывать покупки")
    if list(data.groups["all"]) != list(range(n)):
        raise ValueError("Порядок списка всех покупок не совпал с P10")
    ids = sorted(range(n), key=data.names.__getitem__)
    cents = [_cents(data.marks[i]) for i in ids]
    caps = [int(data.lot_caps[i]) for i in ids]
    base = [int(q) for q in data.baseline]
    target = _cents(data.budgets["all"])
    base_total = sum(base[i] * _cents(data.marks[i]) for i in range(n))
    if base_total != target or any(
        base[i] < 0 or base[i] > int(data.lot_caps[i]) for i in range(n)
    ):
        raise ValueError("Контроль не соответствует бюджету или потолкам")
    bsmall = sum(base[i] * _cents(data.marks[i]) for i in original_small)
    blarge = sum(base[i] * _cents(data.marks[i]) for i in original_large)
    if bsmall != _cents(data.budgets[small], positive=False) or blarge != _cents(
        data.budgets[large], positive=False
    ):
        raise ValueError("Контрольные бюджеты групп не совпали")
    thresholds = {str(p): target * p // 100 for p in PERCENTAGES}
    counters = {
        str(p): {
            "limit_cents": thresholds[str(p)],
            "exact_total": 0,
            "distinct": 0,
            "design_pass": 0,
            "variance_pass": 0,
            "cash_pass": 0,
            "all_pass": 0,
        }
        for p in PERCENTAGES
    }
    receipt = {
        "status": None,
        "complete": False,
        "visited_nodes": 0,
        "enumerated": 0,
        "processed": 0,
        "support_shifts": sum(
            min(cap, target // price) + 1
            for cap, price in zip(caps, cents, strict=True)
        ),
        "total_budget_cents": target,
        "baseline_group_budgets_cents": {small: bsmall, large: blarge},
        "selection_percent": SELECTED_PERCENT,
        "cash_limit_usd": str(cash_limit),
        "thresholds": counters,
        "min_nonzero_transfer_cents": None,
        "selected_lots": base,
        "design_mean_log_gaps": {tag: 0.0 for tag in (*tags, "all")},
        "variance": None,
        "baseline_variance": None,
        "selected": None,
    }

    def fallback(reason):
        receipt["status"] = reason
        return base, receipt

    if n > MAX_NAMES:
        return fallback("name_limit")
    if target > MAX_TARGET_CENTS:
        return fallback("target_limit")
    if receipt["support_shifts"] > MAX_SUPPORT_SHIFTS:
        return fallback("support_work_limit")
    suffix = supports(cents, caps, target)
    if not (suffix[0] >> target) & 1:
        raise ValueError("Контроль не достижим")
    designs = {}
    for tag, cols in data.groups.items():
        returns = np.asarray(design_net[:, cols], dtype=float)
        weights = np.array([float(D(base[i]) * data.marks[i] / data.nav) for i in cols])
        wealth = 1 + returns @ weights
        if not np.isfinite(wealth).all() or (wealth <= 0).any():
            raise ValueError("Некорректное богатство контроля")
        designs[tag] = cols, returns, wealth
    baseline_weights = np.array(
        [
            float(D(q) * mark / data.budgets["all"])
            for q, mark in zip(base, data.marks, strict=True)
        ]
    )
    baseline_variance = float(baseline_weights @ covariance @ baseline_weights)
    receipt["baseline_variance"] = baseline_variance
    receipt["variance"] = baseline_variance
    index_of = {idx: j for j, idx in enumerate(ids)}
    batch = []
    best = None

    def process():
        nonlocal best
        if not batch:
            return
        array = np.asarray(batch, dtype=np.int64)
        gaps = {}
        for tag, (cols, returns, wealth) in designs.items():
            col_positions = [index_of[i] for i in cols]
            changes = np.array(
                [
                    [
                        float(F((int(q) - base[i]) * data.marks[i]) / F(data.nav))
                        for q, i in zip(row, cols, strict=True)
                    ]
                    for row in array[:, col_positions]
                ]
            )
            values = exact._batch_gaps(changes, returns, wealth)
            for j in np.flatnonzero(np.isfinite(values) & (np.abs(values) <= BOUNDARY)):
                if not np.any(changes[j]):
                    values[j] = 0.0
                else:
                    value = p10.p2_solver._design_delta(changes[j], returns, wealth)
                    values[j] = np.nan if value is None else value
            gaps[tag] = values
        for j, row in enumerate(array):
            lots = [0] * n
            for index, q in zip(ids, row, strict=True):
                lots[index] = int(q)
            signed = (
                sum(lots[i] * _cents(data.marks[i]) for i in original_small) - bsmall
            )
            transfer = abs(signed)
            if transfer and (
                receipt["min_nonzero_transfer_cents"] is None
                or transfer < receipt["min_nonzero_transfer_cents"]
            ):
                receipt["min_nonzero_transfer_cents"] = transfer
            distinct = lots != base
            group_gaps = {
                tag: None if not np.isfinite(values[j]) else float(values[j])
                for tag, values in gaps.items()
            }
            design_pass = all(
                value is not None and value >= 0 for value in group_gaps.values()
            )
            weights = np.array(
                [
                    float(D(q) * mark / data.budgets["all"])
                    for q, mark in zip(lots, data.marks, strict=True)
                ]
            )
            variance = float(weights @ covariance @ weights)
            variance_pass = (
                np.isfinite(variance)
                and variance < baseline_variance - MIN_VARIANCE_IMPROVEMENT
            )
            reserve = sum(
                (
                    D(q) * limit * (1 + data.fee)
                    for q, limit in zip(lots, data.limits, strict=True)
                ),
                D(0),
            )
            cash_pass = reserve <= cash_limit
            joint = distinct and design_pass and variance_pass and cash_pass
            for p in PERCENTAGES:
                entry = counters[str(p)]
                if transfer <= entry["limit_cents"]:
                    entry["exact_total"] += 1
                    entry["distinct"] += int(distinct)
                    entry["design_pass"] += int(design_pass)
                    entry["variance_pass"] += int(variance_pass)
                    entry["cash_pass"] += int(cash_pass)
                    entry["all_pass"] += int(joint)
            if joint and transfer <= thresholds[str(SELECTED_PERCENT)]:
                rank = (variance, tuple(lots[i] for i in ids))
                if best is None or rank < best[0]:
                    best = (rank, lots, group_gaps, signed, reserve)
            receipt["processed"] += 1
        batch.clear()

    try:
        for vector in _vectors(cents, caps, target, suffix, receipt):
            receipt["enumerated"] += 1
            if receipt["enumerated"] > MAX_VECTORS:
                process()
                return fallback("vector_limit")
            batch.append(vector)
            if len(batch) == CHUNK:
                process()
    except SearchLimit as error:
        process()
        return fallback(str(error))
    process()
    receipt["complete"] = True
    if best is None:
        return fallback("no_admissible_lower_variance_within_2_percent")
    rank, lots, _, signed, reserve = best
    exact_gaps = p10.design_gaps(lots, data, designs)
    if any(
        value is None or not np.isfinite(value) or value < 0
        for value in exact_gaps.values()
    ):
        return fallback("selected_scalar_design_mismatch")
    receipt.update(
        status="distinct_package",
        selected_lots=lots,
        design_mean_log_gaps=exact_gaps,
        variance=rank[0],
        selected={
            "small_transfer_cents": signed,
            "absolute_transfer_cents": abs(signed),
            "group_budgets_cents": {small: bsmall + signed, large: blarge - signed},
            "reserve_usd": str(reserve),
            "variance_drop": baseline_variance - rank[0],
            "rank": [rank[0], list(rank[1])],
        },
    )
    return lots, receipt
