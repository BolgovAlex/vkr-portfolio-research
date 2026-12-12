"""Выбор покупок по состоянию на сигнале и общим сценариям S06."""

from dataclasses import dataclass
from decimal import Decimal as D
from math import fsum, isclose

import numpy as np

from ..marked_budget_frontier import search as p27

FEE = D("0.0003")
MIN_GAIN = 1e-9
ROLES = ("J", "M", "S", "F")


@dataclass(frozen=True)
class Buy:
    security_id: str
    mark_cents: int
    limit: D
    group: int
    cap: int
    reference_lots: int


@dataclass(frozen=True)
class Forecast:
    gross: tuple[float, ...]
    net: tuple[float, ...]
    refusal: tuple[float, ...]


@dataclass(frozen=True)
class SearchLimits:
    names: int = p27.MAX_NAMES
    target: int = p27.MAX_TARGET_CENTS
    shifts: int = p27.MAX_SUPPORT_SHIFTS
    nodes: int = p27.MAX_NODE_VISITS
    vectors: int = p27.MAX_VECTORS


def worst_mask(contributions):
    """Индекс общей отмены или None, если худшая маска оставляет все покупки."""
    total = fsum(contributions)
    biggest = max(contributions, default=0.0)
    if biggest <= 0:
        return total, None
    return total - biggest, contributions.index(biggest)


def measure(lots, control, forecast, names):
    contributions = tuple(
        (q - m) * net for q, m, net in zip(lots, control, forecast.net, strict=True)
    )
    worst, index = worst_mask(contributions)
    all_masks = {
        name: fsum(contributions[:i] + contributions[i + 1 :])
        for i, name in enumerate(names)
    }
    unmasked = fsum(contributions)
    if not isclose(
        worst, min([unmasked, *all_masks.values()]), rel_tol=1e-13, abs_tol=1e-12
    ):
        raise ArithmeticError("Минимум по общим маскам расходится с явным перебором")
    expected = fsum(q * price for q, price in zip(lots, forecast.gross, strict=True))
    cancelled_gross = 0.0 if index is None else lots[index] * forecast.gross[index]
    return {
        "expected_buys_usd": expected,
        "expected_buys_after_worst_mask_usd": expected - cancelled_gross,
        "worst_gap_usd": worst,
        "gap_without_cancellation_usd": unmasked,
        "worst_cancelled_id": None if index is None else names[index],
        "gap_by_cancelled_id_usd": all_masks,
        "gap_contribution_by_id_usd": dict(zip(names, contributions, strict=True)),
    }


def budget(lots, buys):
    return sum(q * buy.mark_cents for q, buy in zip(lots, buys, strict=True))


def reserve(lots, buys):
    return (1 + FEE) * sum(
        (q * buy.limit for q, buy in zip(lots, buys, strict=True)), D(0)
    )


def enumerate_buckets(buys, cash, target, limits, receipt):
    prices = [buy.mark_cents for buy in buys]
    caps = [buy.cap for buy in buys]
    allowance = receipt["allowance_cents"]
    groups = receipt["group_budget_cents"]
    suffix = p27.supports(prices, caps, target)
    vectors = {}
    lots = [0] * len(buys)
    reserve_units = [buy.limit * (1 + FEE) for buy in buys]

    def visit(i, remaining, total, small, full_reserve):
        if receipt["visited_nodes"] >= limits.nodes:
            raise p27.SearchLimit("node_limit")
        receipt["visited_nodes"] += 1
        large = total - remaining - small
        if small > groups[0] + allowance or large > groups[1] + allowance:
            return
        if i == len(buys):
            if (
                remaining
                or abs(small - groups[0]) > allowance
                or abs(large - groups[1]) > allowance
            ):
                return
            if receipt["enumerated_vectors"] >= limits.vectors:
                raise p27.SearchLimit("vector_limit")
            receipt["enumerated_vectors"] += 1
            if full_reserve > cash:
                receipt["cash_rejected"] += 1
                return
            vectors.setdefault((total, full_reserve), []).append(tuple(lots))
            return

        price = prices[i]
        for q in range(min(caps[i], remaining // price) + 1):
            rest = remaining - q * price
            if (suffix[i + 1] >> rest) & 1:
                lots[i] = q
                visit(
                    i + 1,
                    rest,
                    total,
                    small + (q * price if buys[i].group == 0 else 0),
                    full_reserve + q * reserve_units[i],
                )

    for total in range(target - allowance, target + 1):
        if (suffix[0] >> total) & 1:
            visit(0, total, total, 0, D(0))
    return vectors


def choose_winner(candidates):
    if not candidates:
        return None
    best_gap = max(row[0] for row in candidates)
    tied = (row for row in candidates if best_gap - row[0] <= MIN_GAIN)
    return min(tied, key=lambda row: (-row[1], row[2], row[3]))


def select(buys, cash, covariance, gated, forced, *, limits=SearchLimits()):
    """Перебрать целые векторы один раз и выбрать независимые победители J и F."""
    names = tuple(buy.security_id for buy in buys)
    if names != tuple(sorted(set(names))):
        raise ValueError("Идентификаторы покупок должны быть уникальны и отсортированы")
    if not cash.is_finite() or cash < 0:
        raise ValueError("Некорректная расчетная касса сигнала")
    if any(
        type(buy.mark_cents) is not int
        or buy.mark_cents <= 0
        or not buy.limit.is_finite()
        or buy.limit <= 0
        or buy.group not in (0, 1)
        or type(buy.cap) is not int
        or type(buy.reference_lots) is not int
        or not 0 <= buy.reference_lots <= buy.cap
        for buy in buys
    ):
        raise ValueError("Некорректные цены, группы, лоты или потолки сигнала")
    reference = tuple(buy.reference_lots for buy in buys)
    target = budget(reference, buys)
    group_budgets = [
        sum(buy.mark_cents * buy.reference_lots for buy in buys if buy.group == group)
        for group in range(2)
    ]
    shifts = sum(min(buy.cap, target // buy.mark_cents) + 1 for buy in buys)
    receipt = {
        "status": None,
        "complete": False,
        "reason": None,
        "target_cents": target,
        "allowance_cents": target * 2 // 100,
        "group_budget_cents": group_budgets,
        "cash_usd": str(cash),
        "support_shifts": shifts,
        "visited_nodes": 0,
        "enumerated_vectors": 0,
        "cash_rejected": 0,
        "paired_buckets": 0,
        "variance_eligible": 0,
    }

    def fallback(status, reason, *, complete=False):
        receipt.update(status=status, reason=reason, complete=complete)
        return {role: reference for role in ROLES}, receipt

    if target == 0:
        return fallback("zero_budget", "zero_reference_buys", complete=True)
    if len(buys) > limits.names:
        return fallback("incomplete", "name_limit")
    if target > limits.target:
        return fallback("incomplete", "target_limit")
    if shifts > limits.shifts:
        return fallback("incomplete", "support_work_limit")
    covariance = np.asarray(covariance, dtype=float)
    if covariance.shape != (len(buys), len(buys)) or not np.isfinite(covariance).all():
        raise ValueError("Некорректная размерность или значения ковариации")
    for forecast in (gated, forced):
        if any(
            len(values) != len(buys) or not np.isfinite(values).all()
            for values in (forecast.gross, forecast.net, forecast.refusal)
        ):
            raise ValueError("Некорректный прогноз на сигнале")
    try:
        buckets = enumerate_buckets(buys, cash, target, limits, receipt)
    except p27.SearchLimit as error:
        return fallback("incomplete", str(error))
    if not buckets:
        return fallback("empty_feasible_set", "no_cash_feasible_vector", complete=True)
    if reserve(reference, buys) > cash:
        return fallback(
            "reference_unfunded", "reference_reserve_exceeds_cash", complete=True
        )

    def variance(vector, total):
        weights = np.array(
            [q * buy.mark_cents / total for q, buy in zip(vector, buys, strict=True)]
        )
        return float(weights @ covariance @ weights)

    def distance(vector):
        return sum(
            abs(q - s) * buy.mark_cents
            for q, s, buy in zip(vector, reference, buys, strict=True)
        )

    controls = {}
    candidates = {"J": [], "F": []}
    models = {"J": gated, "F": forced}
    for (total, full_reserve), vectors in buckets.items():
        control = min(vectors, key=lambda vector: (distance(vector), vector))
        controls[total, full_reserve] = control
        if len(vectors) == 1:
            continue
        control_variance = variance(control, total)
        for vector in vectors:
            if (
                vector == control
                or not variance(vector, total)
                < control_variance - p27.MIN_VARIANCE_IMPROVEMENT
            ):
                continue
            receipt["variance_eligible"] += 1
            for role, forecast in models.items():
                contributions = tuple(
                    (q - m) * net
                    for q, m, net in zip(vector, control, forecast.net, strict=True)
                )
                score, _ = worst_mask(contributions)
                if score > MIN_GAIN:
                    candidates[role].append((score, total, full_reserve, vector))

    selected = {role: choose_winner(rows) for role, rows in candidates.items()}
    packages = {
        role: selected[role][3] if selected[role] else reference for role in models
    }
    packages["S"] = reference
    packages["M"] = controls[budget(packages["J"], buys), reserve(packages["J"], buys)]
    receipt.update(
        status="selected" if selected["J"] else "no_robust_candidate",
        reason=None if selected["J"] else "no_gated_gap_above_threshold",
        complete=True,
        paired_buckets=len(controls),
        winners={role: row is not None for role, row in selected.items()},
        positive_candidates={role: len(rows) for role, rows in candidates.items()},
        refusal_probability={
            "limit_conditioned": dict(zip(names, gated.refusal, strict=True)),
            "full_execution": dict(zip(names, forced.refusal, strict=True)),
        },
        packages={},
    )
    for role in ROLES:
        vector = packages[role]
        total, full_reserve = budget(vector, buys), reserve(vector, buys)
        control = controls[total, full_reserve]
        receipt["packages"][role] = {
            "buy_lots": dict(zip(names, vector, strict=True)),
            "matched_lots": dict(zip(names, control, strict=True)),
            "total_cents": total,
            "reserve_usd": str(full_reserve),
            "distance_to_S_cents": distance(vector),
            "variance": variance(vector, total),
            "matched_variance": variance(control, total),
            "limit_conditioned": measure(vector, control, gated, names),
            "full_execution": measure(vector, control, forced, names),
        }
    return packages, receipt
