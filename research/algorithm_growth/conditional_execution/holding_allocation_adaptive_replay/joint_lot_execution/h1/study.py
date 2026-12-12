"""Один перебор P27 и три оценки на одном сигнале H1."""

from dataclasses import dataclass
from fractions import Fraction
from math import fsum

import numpy as np

from ...limit_conditioned_execution import run as p34
from ..selection import (
    FEE,
    MIN_GAIN,
    SearchLimits,
    budget,
    choose_winner,
    enumerate_buckets,
    p27,
    reserve,
)

RULES = ("F", "H", "J")
PAIRS = (("F", "H"), ("H", "J"), ("F", "J"))
TOLERANCE = 1e-12
LIMITS = SearchLimits()


@dataclass(frozen=True)
class Moments:
    probability: tuple
    a: tuple
    b: tuple
    F: tuple
    H: tuple
    J: tuple


def moments(probability, a, b, full, gated):
    arrays = tuple(
        tuple(float(value) for value in column)
        for column in (probability, a, b, full, gated)
    )
    if len({len(column) for column in arrays}) != 1 or not np.isfinite(arrays).all():
        raise ValueError("Разошлись размерности или значения моментов")
    p, a, b, full, gated = arrays
    hybrid = []
    for chance, mean, filled, forced, joint in zip(p, a, b, full, gated, strict=True):
        if not (0 <= chance <= 1 and 0 <= filled <= mean and mean > 0):
            raise ValueError("Некорректная вероятность или ожидаемая цена")
        if filled == 0 and joint != 0:
            raise ValueError("Нулевые покупки при ненулевом денежном вкладе")
        if filled == mean:
            hybrid.append(forced)
        else:
            hybrid.append(filled * forced / mean if filled else 0.0)
    return Moments(p, a, b, full, tuple(hybrid), gated)


def forecast(history, law, buys):
    """По P34 интегрировать независимый хвост после общего первого блока."""
    marks = [Fraction(buy.mark_cents, 100) for buy in buys]
    limits = [Fraction(buy.limit) for buy in buys]
    first, _, fills, boundary = p34.first_block_masks(history, law, marks, limits)
    tail = p34.prefix_factors(history, law, 1).mean(axis=0)
    terminal = (1 + law) * tail
    if not ((first > 0).all() and (terminal > 0).all()):
        raise ValueError("В P34 нужны положительные цены")
    scale = np.array([float(mark) for mark in marks])
    # Xr = Y - (1+c)X, та же численная форма, что в A2
    net = terminal - first * (1 + float(FEE))
    result = moments(
        fills.mean(axis=0),
        first.mean(axis=0) * scale,
        (fills * first).mean(axis=0) * scale,
        net.mean(axis=0) * scale,
        (fills * net).mean(axis=0) * scale,
    )
    return result, boundary


def moments_by_name(names, stats):
    return {
        key: {
            "p": stats.probability[i],
            "a": stats.a[i],
            "b": stats.b[i],
            "F": stats.F[i],
            "H": stats.H[i],
            "J": stats.J[i],
            "J_minus_H": stats.J[i] - stats.H[i],
            "J_over_b": stats.J[i] / stats.b[i] if stats.b[i] else None,
        }
        for i, key in enumerate(names)
    }


def mask_totals(values):
    whole = fsum(values)
    return (
        whole,
        *(
            fsum(values[:i] + values[i + 1 :]) if part else whole
            for i, part in enumerate(values)
        ),
    )


def evaluate(vector, matched, coefficients):
    contributions = tuple(
        (q - m) * value
        for q, m, value in zip(vector, matched, coefficients, strict=True)
    )
    masks = mask_totals(contributions)
    removed = max(contributions, default=0.0)
    index = contributions.index(removed) + 1 if removed > 0 else 0
    worst = masks[0] - max(0.0, removed)
    if not (
        abs(worst - min(masks)) <= TOLERANCE and abs(worst - masks[index]) <= TOLERANCE
    ):
        raise ArithmeticError("Явный минимум по маскам расходится с формулой")
    return {
        "contribution_by_id": contributions,
        "score_by_mask": masks,
        "minimum_score": worst,
        "worst_mask_index": index,
    }


def purchases(lots, stats):
    return {
        kind: mask_totals(
            tuple(q * price for q, price in zip(lots, means, strict=True))
        )
        for kind, means in (("forced", stats.a), ("limited", stats.b))
    }


def package(vector, matched, buys, covariance, stats):
    total = budget(vector, buys)
    weights = np.array(
        [q * buy.mark_cents / total for q, buy in zip(vector, buys, strict=True)]
    )
    control_weights = np.array(
        [q * buy.mark_cents / total for q, buy in zip(matched, buys, strict=True)]
    )
    return {
        "lots": vector,
        "matched_lots": matched,
        "total_cents": total,
        "reserve_usd": reserve(vector, buys),
        "variance": float(weights @ covariance @ weights),
        "matched_variance": float(control_weights @ covariance @ control_weights),
        "scores": {
            rule: evaluate(vector, matched, getattr(stats, rule)) for rule in RULES
        },
        "purchases_by_mask": purchases(vector, stats),
        "matched_purchases_by_mask": purchases(matched, stats),
    }


def decompose(old, new, left, right, stats):
    """Члены из §5 B2 и вклад смены ближайшего контроля."""
    m_old = old["scores"][left]["worst_mask_index"]
    m_new = new["scores"][right]["worst_mask_index"]
    old_v = old["scores"][left]
    new_on_old = old["scores"][right]
    new_v = new["scores"][right]
    fixed = new_on_old["score_by_mask"][m_old] - old_v["score_by_mask"][m_old]
    mask_gap = new_on_old["score_by_mask"][m_old] - new_on_old["minimum_score"]
    reselection = new_v["minimum_score"] - new_on_old["minimum_score"]
    change = new_v["minimum_score"] - old_v["minimum_score"]
    coefficients = getattr(stats, right)

    def at_new_mask(after, before):
        return fsum(
            (q - m) * v
            for i, (q, m, v) in enumerate(
                zip(after, before, coefficients, strict=True), 1
            )
            if i != m_new
        )

    buy_change = at_new_mask(new["lots"], old["lots"])
    comparison_base_change = at_new_mask(old["matched_lots"], new["matched_lots"])
    mask_alignment = new_on_old["score_by_mask"][m_new] - new_on_old["minimum_score"]
    identities = (
        fixed - mask_gap + reselection - change,
        buy_change + comparison_base_change + mask_alignment - reselection,
    )
    if any(abs(value) > TOLERANCE for value in identities):
        raise ArithmeticError("Разложение балла не совпало с прямой разностью")
    return {
        "on_old_package_and_mask_usd": fixed,
        "mask_gap_subtracted_usd": mask_gap,
        "reselection_usd": reselection,
        "change_usd": change,
        "old_mask_index": m_old,
        "new_mask_index": m_new,
        "old_package_new_rule_mask_index": new_on_old["worst_mask_index"],
        "matched_control_changed": old["matched_lots"] != new["matched_lots"],
        "new_mask_buy_change_usd": buy_change,
        "new_mask_control_change_usd": comparison_base_change,
        "old_package_mask_alignment_usd": mask_alignment,
    }


def search(buys, cash, covariance, stats, emit, *, limits=LIMITS):
    names = tuple(buy.security_id for buy in buys)
    if names != tuple(sorted(set(names))):
        raise ValueError("Имена покупок должны быть уникальны и отсортированы")
    if not cash.is_finite() or cash < 0:
        raise ValueError("Некорректная расчетная касса")
    if any(
        buy.mark_cents <= 0
        or not buy.limit.is_finite()
        or buy.limit <= 0
        or buy.group not in (0, 1)
        or not 0 <= buy.reference_lots <= buy.cap
        for buy in buys
    ):
        raise ValueError("Некорректные цены, группы или лоты")
    reference = tuple(buy.reference_lots for buy in buys)
    target = budget(reference, buys)
    groups = [
        sum(buy.mark_cents * buy.reference_lots for buy in buys if buy.group == group)
        for group in range(2)
    ]
    shifts = sum(min(buy.cap, target // buy.mark_cents) + 1 for buy in buys)
    receipt = {
        "complete": False,
        "target_cents": target,
        "allowance_cents": target * 2 // 100,
        "group_budget_cents": groups,
        "cash_usd": cash,
        "support_shifts": shifts,
        "visited_nodes": 0,
        "enumerated_vectors": 0,
        "cash_rejected": 0,
        "paired_buckets": 0,
        "nearest_control": 0,
        "variance_rejected": 0,
        "variance_eligible": 0,
    }

    def blocked(status, reason, *, complete=False):
        return {
            **receipt,
            "status": status,
            "reason": reason,
            "complete": complete,
            "reference_lots": reference,
            "pairs": None,
            "winners": None,
        }

    if not target:
        return blocked("zero_budget", "zero_reference_buys", complete=True)
    for size, limit, reason in (
        (len(buys), limits.names, "name_limit"),
        (target, limits.target, "target_limit"),
        (shifts, limits.shifts, "support_work_limit"),
    ):
        if size > limit:
            return blocked("incomplete", reason)
    covariance = np.asarray(covariance, dtype=float)
    if covariance.shape != (len(buys), len(buys)) or not np.isfinite(covariance).all():
        raise ValueError("Некорректная ковариация")
    if len(stats.a) != len(buys):
        raise ValueError("Разошлись прогноз и множество покупок")
    try:
        buckets = enumerate_buckets(buys, cash, target, limits, receipt)
    except p27.SearchLimit as error:
        return blocked("incomplete", str(error))
    if not buckets:
        return blocked("empty_feasible_set", "no_cash_feasible_vector", complete=True)
    if reserve(reference, buys) > cash:
        return blocked(
            "reference_unfunded", "reference_reserve_exceeds_cash", complete=True
        )

    def distance(vector):
        return sum(
            abs(q - s) * buy.mark_cents
            for q, s, buy in zip(vector, reference, buys, strict=True)
        )

    candidates = {rule: [] for rule in RULES}
    controls = {}
    stages = {"-".join(pair): set() for pair in PAIRS}
    for total, full_reserve in sorted(buckets):
        vectors = buckets[total, full_reserve]
        control = min(vectors, key=lambda vector: (distance(vector), vector))
        controls[total, full_reserve] = control
        receipt["paired_buckets"] += 1
        encoded = np.array(
            [q * buy.mark_cents / total for q, buy in zip(control, buys, strict=True)]
        )
        matched_variance = float(encoded @ covariance @ encoded)
        for vector in sorted(vectors):
            encoded = np.array(
                [
                    q * buy.mark_cents / total
                    for q, buy in zip(vector, buys, strict=True)
                ]
            )
            variance = float(encoded @ covariance @ encoded)
            row = {
                "total_cents": total,
                "reserve_usd": full_reserve,
                "lots": vector,
                "matched_lots": control,
                "distance_to_S_cents": distance(vector),
                "variance": variance,
                "matched_variance": matched_variance,
            }
            if vector == control:
                status = "nearest_control"
                row["purchases_by_mask"] = purchases(vector, stats)
            elif variance >= matched_variance - p27.MIN_VARIANCE_IMPROVEMENT:
                status = "variance_rejected"
            else:
                status = "variance_eligible"
                row.update(package(vector, control, buys, covariance, stats))
                for rule, score in row["scores"].items():
                    score["passes"] = score["minimum_score"] > MIN_GAIN
                    if score["passes"]:
                        candidates[rule].append(
                            (score["minimum_score"], total, full_reserve, vector)
                        )
                for left, right in PAIRS:
                    prior, current = (row["scores"][name] for name in (left, right))
                    changes = stages[f"{left}-{right}"]
                    if prior["score_by_mask"] != current["score_by_mask"]:
                        changes.add("mask_scores")
                    if prior["passes"] != current["passes"]:
                        changes.add("score_threshold")
            receipt[status] += 1
            row["status"] = status
            emit(row)

    winners = {}
    for rule in RULES:
        winner = choose_winner(candidates[rule])
        vector = winner[3] if winner else reference
        matched = controls[budget(vector, buys), reserve(vector, buys)]
        winners[rule] = {
            **package(vector, matched, buys, covariance, stats),
            "status": "selected" if winner else "fallback_to_S",
            "reason": None if winner else "no_score_above_threshold",
        }
    pairs = {}
    for left, right in PAIRS:
        old, new = winners[left], winners[right]
        changes = stages[f"{left}-{right}"]
        differences = tuple(
            q - m for q, m in zip(new["lots"], old["lots"], strict=True)
        )
        if any(differences):
            changes.add("package")
        if getattr(stats, left) != getattr(stats, right):
            changes.add("per_name_forecast")
        order = ["per_name_forecast", "mask_scores", "score_threshold", "package"]
        pairs[f"{left}-{right}"] = {
            "different_order": any(differences),
            "l1_lots": sum(abs(q) for q in differences),
            "changed_names": sum(bool(q) for q in differences),
            "first_divergent_stage": next(
                (step for step in order if step in changes), None
            ),
            "divergent_stages": [step for step in order if step in changes],
            **decompose(old, new, left, right, stats),
        }
    return {
        **receipt,
        "status": "complete",
        "complete": True,
        "feasible_vectors": receipt["enumerated_vectors"] - receipt["cash_rejected"],
        "positive_candidates": {rule: len(rows) for rule, rows in candidates.items()},
        "reference_lots": reference,
        "pairs": pairs,
        "winners": winners,
    }
