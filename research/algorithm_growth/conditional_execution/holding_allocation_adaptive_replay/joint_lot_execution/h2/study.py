"""Моменты P34, явные общие отмены и денежное разложение H2."""

from dataclasses import dataclass
from fractions import Fraction
from math import fsum

import numpy as np

from ...limit_conditioned_execution import run as p34
from ..selection import FEE, MIN_GAIN, Forecast

RULES = ("F", "H", "J")
PAIRS = (("F", "H"), ("H", "J"), ("F", "J"))
TOLERANCE = 1e-12
STAGES = ("per_name_forecast", "mask_scores", "score_threshold", "package")


@dataclass(frozen=True)
class Moments:
    probability: tuple
    a: tuple
    b: tuple
    F: tuple
    H: tuple
    J: tuple


def moments(probability, a, b, full, gated):
    columns = tuple(
        tuple(float(value) for value in column)
        for column in (probability, a, b, full, gated)
    )
    if len({len(column) for column in columns}) != 1 or not np.isfinite(columns).all():
        raise ValueError("Разошлись размерности или значения моментов H2")
    probability, a, b, full, gated = columns
    hybrid = []
    for p, mean, filled, forced, joint in zip(
        probability, a, b, full, gated, strict=True
    ):
        if not (0 <= p <= 1 and 0 <= filled <= mean and mean > 0):
            raise ValueError("Некорректная вероятность или ожидаемая цена")
        if filled == 0 and joint != 0:
            raise ValueError("Нулевые покупки при ненулевом денежном вкладе")
        if filled == 0:
            hybrid.append(0.0)
        elif filled == mean:
            hybrid.append(forced)
        else:
            hybrid.append(filled * forced / mean)
    if not np.isfinite(hybrid).all():
        raise ArithmeticError("Нечисловой денежный вклад H")
    return Moments(probability, a, b, full, tuple(hybrid), gated)


def forecast(history, law, buys):
    """Воспроизвести сигнальные моменты на общем первом блоке и хвосте P34."""
    marks = [Fraction(buy.mark_cents, 100) for buy in buys]
    limits = [Fraction(buy.limit) for buy in buys]
    first, _, fills, boundary = p34.first_block_masks(history, law, marks, limits)
    tail = p34.prefix_factors(history, law, 1).mean(axis=0)
    terminal = (1 + law) * tail
    if not ((first > 0).all() and (terminal > 0).all()):
        raise ValueError("В P34 нужны положительные цены")
    scale = np.array([float(mark) for mark in marks])
    net = terminal - first * (1 + float(FEE))
    stats = moments(
        fills.mean(axis=0),
        first.mean(axis=0) * scale,
        (fills * first).mean(axis=0) * scale,
        net.mean(axis=0) * scale,
        (fills * net).mean(axis=0) * scale,
    )
    return stats, boundary


def forecast_models(stats):
    refused = tuple(1 - p for p in stats.probability)
    return (
        Forecast(stats.b, stats.J, refused),
        Forecast(stats.a, stats.F, (0.0,) * len(stats.a)),
        {"H": Forecast(stats.b, stats.H, refused)},
    )


def moments_by_name(names, stats):
    return {
        name: {
            "p": stats.probability[i],
            "a": stats.a[i],
            "b": stats.b[i],
            "F": stats.F[i],
            "H": stats.H[i],
            "J": stats.J[i],
            "J_minus_H": stats.J[i] - stats.H[i],
            "J_over_b": stats.J[i] / stats.b[i] if stats.b[i] else None,
        }
        for i, name in enumerate(names)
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
    biggest = max(contributions, default=0.0)
    index = contributions.index(biggest) + 1 if biggest > 0 else 0
    worst = masks[0] - max(0.0, biggest)
    if abs(worst - min(masks)) > TOLERANCE or abs(worst - masks[index]) > TOLERANCE:
        raise ArithmeticError("Явный минимум по маскам расходится с формулой")
    return {
        "contribution_by_id": contributions,
        "score_by_mask": masks,
        "minimum_score": worst,
        "worst_mask_index": index,
        "passes": worst > MIN_GAIN,
    }


def purchases(lots, stats):
    return {
        kind: mask_totals(
            tuple(q * price for q, price in zip(lots, means, strict=True))
        )
        for kind, means in (("forced", stats.a), ("limited", stats.b))
    }


def money_by_mask(lots, matched, stats):
    return {
        "scores": {
            rule: evaluate(lots, matched, getattr(stats, rule)) for rule in RULES
        },
        "purchases_by_mask": purchases(lots, stats),
        "matched_purchases_by_mask": purchases(matched, stats),
    }


def decompose(old, new, left, right, stats):
    """Расчет членов §5 B2 при смене оценки, маски, заявки и контроля."""
    old_score = old["scores"][left]
    new_on_old = old["scores"][right]
    new_score = new["scores"][right]
    m_old = old_score["worst_mask_index"]
    m_new = new_score["worst_mask_index"]
    fixed = new_on_old["score_by_mask"][m_old] - old_score["score_by_mask"][m_old]
    mask_gap = new_on_old["score_by_mask"][m_old] - new_on_old["minimum_score"]
    reselection = new_score["minimum_score"] - new_on_old["minimum_score"]
    change = new_score["minimum_score"] - old_score["minimum_score"]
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
    control_change = at_new_mask(old["matched_lots"], new["matched_lots"])
    mask_alignment = new_on_old["score_by_mask"][m_new] - new_on_old["minimum_score"]
    identities = (
        fixed - mask_gap + reselection - change,
        buy_change + control_change + mask_alignment - reselection,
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
        "new_mask_control_change_usd": control_change,
        "old_package_mask_alignment_usd": mask_alignment,
    }


def compare_pairs(winners, stats, observed):
    pairs = {}
    for left, right in PAIRS:
        old, new = winners[left], winners[right]
        changes = set(observed[left, right])
        differences = tuple(
            q - m for q, m in zip(new["lots"], old["lots"], strict=True)
        )
        if any(differences):
            changes.add("package")
        if getattr(stats, left) != getattr(stats, right):
            changes.add("per_name_forecast")
        stages = [step for step in STAGES if step in changes]
        pairs[f"{left}-{right}"] = {
            "different_order": any(differences),
            "l1_lots": sum(abs(q) for q in differences),
            "changed_names": sum(bool(q) for q in differences),
            "first_divergent_stage": stages[0] if stages else None,
            "divergent_stages": stages,
            **decompose(old, new, left, right, stats),
        }
    return pairs


def search(buys, cash, covariance, stats, *, emit=None, limits=None):
    """Повторить один полный поток J2 с добавленной оценкой H."""
    from ..j2 import selection as j2

    names = tuple(buy.security_id for buy in buys)
    gated, forced, extra = forecast_models(stats)
    observed = {pair: set() for pair in PAIRS}
    positive = dict.fromkeys(RULES, 0)

    def observe(candidate):
        row = {
            "total_cents": candidate.total_cents,
            "reserve_usd": str(candidate.reserve_usd),
            "lots": candidate.lots,
            "cash_ok": candidate.cash_ok,
            "matched_lots": candidate.matched,
            "stage": candidate.stage,
        }
        if candidate.stage == "variance_pass":
            row.update(money_by_mask(candidate.lots, candidate.matched, stats))
            scores = row["scores"]
            for rule in RULES:
                positive[rule] += scores[rule]["passes"]
            for left, right in PAIRS:
                prior, current = scores[left], scores[right]
                changes = observed[left, right]
                if prior["score_by_mask"] != current["score_by_mask"]:
                    changes.add("mask_scores")
                if prior["passes"] != current["passes"]:
                    changes.add("score_threshold")
        elif candidate.matched == candidate.lots:
            row.update(money_by_mask(candidate.lots, candidate.matched, stats))
        if emit is not None:
            emit(row)

    packages, receipt = j2.evaluate(
        buys,
        cash,
        covariance,
        gated,
        forced,
        extra=extra,
        observe=observe,
        limits=j2.DEFAULT_LIMITS if limits is None else limits,
    )
    if not receipt["complete"] or not receipt.get("packages"):
        return receipt, None, None
    if positive != receipt["positive_candidates"]:
        raise ArithmeticError("Не совпали счетчики положительных баллов F, H, J")
    winners = {}
    for role in RULES:
        detail = receipt["packages"][role]
        vector = packages[role]
        matched = tuple(detail["matched_lots"][name] for name in names)
        if vector != tuple(detail["buy_lots"][name] for name in names):
            raise ArithmeticError(f"Разошлись лоты победителя {role}")
        winners[role] = {
            "lots": vector,
            "matched_lots": matched,
            "total_cents": detail["total_cents"],
            "reserve_usd": detail["reserve_usd"],
            "variance": detail["variance"],
            "matched_variance": detail["matched_variance"],
            "status": "selected" if receipt["winners"][role] else "fallback_to_S",
            **money_by_mask(vector, matched, stats),
        }
    return receipt, winners, compare_pairs(winners, stats, observed)
