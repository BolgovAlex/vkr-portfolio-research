"""Построение и допуск заявок по данным закрытия сигнала."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal as D
from fractions import Fraction as F

import numpy as np

from ..exact_replay import run as p22
from ..limit_conditioned_execution import run as p34
from .selection import FEE, ROLES, Buy, Forecast, select

PASSED = "passed_design_and_independent_checks"


@dataclass(frozen=True)
class Signal:
    day: date
    seed: int
    held: dict
    prices: dict
    nav: D
    cash: D
    band: D


@dataclass(frozen=True)
class Batch:
    weights: dict
    orders: tuple
    audit: dict


def forecasts(history, law, buys):
    """Цена первого закрытия и ожидаемая цена после двух блоков по P34."""
    marks = [F(buy.mark_cents, 100) for buy in buys]
    limits = [F(buy.limit) for buy in buys]
    first, _, fills, boundary = p34.first_block_masks(history, law, marks, limits)
    # От сигнала до терминала 22 перехода, от первого закрытия 21
    terminal = (1 + law) * p34.prefix_factors(history, law, 1).mean(axis=0)
    price_scale = np.array([float(mark) for mark in marks])
    net = terminal - first * (1 + float(FEE))

    def aggregate(allowed):
        return Forecast(
            tuple((allowed * first).mean(axis=0) * price_scale),
            tuple((allowed * net).mean(axis=0) * price_scale),
            tuple(1 - allowed.mean(axis=0)),
        )

    return aggregate(fills), aggregate(np.ones_like(fills)), boundary


def standard(
    signal, context, gate, config, profile, grid, native_choose, settings, *, first
):
    args = (
        context,
        profile,
        config,
        signal.held,
        signal.prices,
        signal.nav,
        signal.cash,
        FEE,
        signal.band,
        signal.seed,
    )
    native = native_choose(*args[:3], "equal", *args[3:-1], grid, args[-1])
    weights, orders, audit = p22.decide(gate, *args, native, first, settings)
    return native, Batch(weights, tuple(orders), audit)


def joint_plan(signal, context, native, reference):
    """Выбрать состав по текущей книге, проектным путям и свободной кассе."""
    orders = sorted(row for row in native[1] if row[1] > 0)
    baseline = {key: int(q) for key, q, _ in reference.orders if q > 0}
    sales = tuple(row for row in reference.orders if row[1] < 0)
    if not baseline:
        return dict.fromkeys(ROLES, reference.orders), {
            "status": "zero_budget",
            "reason": reference.audit.get("policy_reason"),
        }
    if reference.audit.get("policy_status") != "baseline":
        return dict.fromkeys(ROLES, reference.orders), {
            "status": "reference_fallback",
            "reason": reference.audit.get("policy_reason"),
        }
    if sales != tuple(row for row in native[1] if row[1] < 0):
        raise ValueError("Штатная обработка изменила продажи")
    original = {key: int(q) for key, q, _ in orders}
    if not baseline.keys() <= original.keys() or len(original) != len(orders):
        raise ValueError("Штатные покупки не входят в исходную поддержку")
    ranking = sorted(
        original, key=lambda key: (signal.prices[key] * original[key], key)
    )
    small = set(ranking[: len(ranking) // 2])
    maximum = max(q * signal.prices[key] for key, q in baseline.items())
    marks = {key: signal.prices[key] for key in original}
    if any(100 * mark != int(100 * mark) for mark in marks.values()):
        raise ValueError("Сигнальная цена покупки должна выражаться целыми центами")
    buys = tuple(
        Buy(
            key,
            int(marks[key] * 100),
            limit,
            int(key not in small),
            min(original[key], int(maximum // marks[key])),
            baseline.get(key, 0),
        )
        for key, _, limit in orders
    )
    names, history, law, _, _, design, _ = context
    columns = [names.index(buy.security_id) for buy in buys]
    law = law[:, columns]
    gated, forced, boundary = forecasts(history[:, columns], law, buys)
    covariance = np.atleast_2d(np.cov(law, rowvar=False, ddof=1))
    packages, receipt = select(buys, signal.cash, covariance, gated, forced)
    receipt["limit_boundary"] = boundary
    if receipt.get("packages"):
        prices = np.array([buy.mark_cents / 100 for buy in buys])
        terminal = design[:, -1, columns]
        cost = np.array([float(buy.limit * (1 + FEE)) for buy in buys]) - prices
        net = terminal - cost / prices
        groups = {
            "all": list(range(len(buys))),
            "small_capacity": [i for i, buy in enumerate(buys) if buy.group == 0],
            "large_capacity": [i for i, buy in enumerate(buys) if buy.group == 1],
        }
        for detail in receipt["packages"].values():
            q = np.array(list(detail["buy_lots"].values()))
            m = np.array(list(detail["matched_lots"].values()))
            # Диагностика P33 по тем же годовым путям, по каждой маске отдельно
            detail["annual_design_log_gaps"] = {
                name: p22.p19.group.p2_solver._design_delta(
                    ((q - m) * prices / float(signal.nav))[indices],
                    net[:, indices],
                    1 + net[:, indices] @ (m * prices / float(signal.nav))[indices],
                )
                for name, indices in groups.items()
            }
    proposed = {
        role: sales
        + tuple(
            (buy.security_id, D(q), buy.limit)
            for buy, q in zip(buys, packages[role], strict=True)
            if q
        )
        for role in ROLES
    }
    if proposed["S"] != reference.orders:
        raise ValueError("Перебор изменил штатную заявку S")
    return proposed, receipt


def admit(signal, context, orders, gate, config, profile, reference, settings):
    """Проверить фиксированный пакет обеими штатными реконструкциями и M05."""
    if orders == reference.orders:
        return reference, None if reference.audit.get(
            "status"
        ) == PASSED else "reference_not_admitted"
    held, prices = signal.held, signal.prices
    positions = dict(held)
    for key, qty, _ in orders:
        positions[key] = positions.get(key, D(0)) + qty
    if any(q < 0 or q != int(q) for q in positions.values()):
        return None, "invalid_position_encoding"
    if not all(key in prices and prices[key] > 0 for key in positions):
        return None, "missing_position_mark"
    reserve = sum((q * limit * (1 + FEE) for _, q, limit in orders if q > 0), D(0))
    if reserve > signal.cash:
        return None, "insufficient_settled_cash"
    epsilon = D(settings["encoding_tolerance"])
    weights = {
        key: (q + epsilon) * prices[key] / signal.nav
        for key, q in positions.items()
        if q
    }
    if sum(weights.values(), D(0)) > D(settings["target_equity_cap"]):
        return None, "target_equity_cap"
    generator_input = (weights, prices, held, signal.nav, signal.cash, FEE, signal.band)
    if (
        tuple(gate.replay.nominal_orders(*generator_input)) != orders
        or gate.replay.independent_orders(*generator_input) != orders
    ):
        return None, "order_generators_mismatch"
    names, history, law, covariance, _, design, digest = context
    states = gate.projected(held, prices, signal.nav, signal.cash, orders, FEE)
    risk_design = gate.assess(design, names, covariance, states, profile)
    if not gate.all_admissible(risk_design, profile, config, False):
        return None, {"reason": "design_risk_failed", "risk": risk_design}
    risk = gate.independent_assess(
        names, history, law, covariance, states, profile, config, signal.seed
    )
    if not gate.all_admissible(risk, profile, config, True):
        return None, {"reason": "independent_risk_failed", "risk": risk}
    return Batch(
        weights,
        orders,
        {
            **reference.audit,
            "status": PASSED,
            "policy_status": "frozen_joint_package",
            "policy_reason": "admitted_fixed_package",
            "selection_draws_sha256": digest,
            "submitted_design_states": risk_design,
            "independent_candidate_before_fallback": risk,
            "two_order_generators_match": True,
            "policy_limit_reserve_usd": reserve,
        },
    ), None
