"""Потоковый полный отбор J2 с экономикой A2 и точным резервом."""

import json
from dataclasses import dataclass
from decimal import Decimal as D
from decimal import getcontext, localcontext
from hashlib import sha256
from math import isfinite
from pickle import HIGHEST_PROTOCOL, UnpicklingError, dump, load
from tempfile import TemporaryFile

import numpy as np

from ..selection import MIN_GAIN, ROLES, budget, measure, p27, reserve, worst_mask
from .traversal import SearchLimits, SearchStopped, Traversal, counters

CANONICAL_VERSION = "j2-candidates-v1"
PARTIAL_VERSION = "j2-candidates-partial-v1"
RESERVE_FACTOR = D("1.0003")
DEFAULT_LIMITS = SearchLimits()


@dataclass(frozen=True)
class Candidate:
    total_cents: int
    reserve_usd: D
    lots: tuple[int, ...]
    cash_ok: bool
    matched: tuple[int, ...] | None
    stage: str


def integer_decimal(value):
    parts = value.as_tuple()
    coefficient = 0
    for digit in parts.digits:
        coefficient = 10 * coefficient + digit
    return coefficient, parts.exponent


class ReserveScale:
    """Общая шкала резервов в единицах 10^exponent USD."""

    def __init__(self, buys, cash, target):
        self.buys = buys
        limits = [integer_decimal(buy.limit) for buy in buys]
        self.exponent = min(exponent for _, exponent in limits) - 4
        self.units = [
            coefficient * 10_003 * 10 ** (exponent - 4 - self.exponent)
            for coefficient, exponent in limits
        ]
        coefficient, exponent = integer_decimal(cash)
        delta = exponent - self.exponent
        self.cash_units = (
            coefficient * 10**delta if delta >= 0 else coefficient // 10**-delta
        )
        maximum = max(
            max(self.units),
            sum(
                unit * min(buy.cap, target // buy.mark_cents)
                for unit, buy in zip(self.units, buys, strict=True)
            ),
        )
        # Все промежуточные вклады, суммы и резерв по формуле неотрицательны
        # Их целые коэффициенты на общей шкале ограничены maximum
        context = getcontext()
        digits = D(maximum).adjusted() + 1
        self.proven = (
            digits <= context.prec
            and self.exponent >= context.Emin
            and self.exponent + digits - 1 <= context.Emax
        )

    def amount(self, units):
        # Конструктор из кортежа не округляет значение по текущей точности
        return D((0, D(units).as_tuple().digits, self.exponent))

    def verify(self, lots, units):
        if self.proven:
            return
        expected = self.amount(units)
        sequential = sum(
            (
                q * (buy.limit * RESERVE_FACTOR)
                for q, buy in zip(lots, self.buys, strict=True)
            ),
            D(0),
        )
        if sequential != expected or reserve(lots, self.buys) != expected:
            raise SearchStopped("j2_reserve_precision")


class Journal:
    def __init__(self, names, output, receipt, *, partial=False):
        self.output = output
        self.receipt = receipt
        self.hash = sha256()
        self.encode = json.JSONEncoder(
            ensure_ascii=True, separators=(",", ":"), allow_nan=False
        ).encode
        prefix = "partial" if partial else "canonical"
        self.bytes_key = f"{prefix}_bytes"
        self.rows_key = f"{prefix}_rows"
        version = PARTIAL_VERSION if partial else CANONICAL_VERSION
        self.receipt[self.bytes_key] = 0
        self.receipt[self.rows_key] = 0
        self.write([version, names])

    def write(self, row):
        line = self.encode(row).encode("ascii") + b"\n"
        if self.output is not None and self.output.write(line) != len(line):
            raise OSError("Неполная запись канонического перечня")
        self.hash.update(line)
        self.receipt[self.bytes_key] += len(line)

    def record(self, total, amount, lots, cash_ok, control, stage):
        rendered = format(amount, "f")
        if "." in rendered:
            rendered = rendered.rstrip("0").rstrip(".")
        self.write([total, rendered, lots, cash_ok, control, stage])
        self.receipt[self.rows_key] += 1


def spool_rows(stream):
    stream.seek(0)
    while True:
        try:
            yield load(stream)
        except EOFError:
            return


def save_partial(names, output, receipt, spool, scale):
    if output is None:
        return
    try:
        journal = Journal(names, output, receipt, partial=True)
        for total, units, lots, funded in spool_rows(spool):
            stage = "pending_control" if funded else "cash_rejected"
            journal.record(total, scale.amount(units), lots, funded, None, stage)
        receipt["partial_sha256"] = journal.hash.hexdigest()
    except (OSError, MemoryError, ArithmeticError, UnpicklingError) as error:
        receipt["partial_journal_error"] = type(error).__name__


def validate_orders(buys, cash):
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
    return names


def validate_models(models, covariance, size):
    covariance = np.asarray(covariance, dtype=float)
    if covariance.shape != (size, size) or not np.isfinite(covariance).all():
        raise ValueError("Некорректная размерность или значения ковариации")
    for forecast in models.values():
        if any(
            len(values) != size or not np.isfinite(values).all()
            for values in (forecast.gross, forecast.net, forecast.refusal)
        ):
            raise ValueError("Некорректный прогноз на сигнале")
    return covariance


def variance(lots, marks, total, covariance):
    weights = np.array(
        [q * price / total for q, price in zip(lots, marks, strict=True)]
    )
    value = float(weights @ covariance @ weights)
    if not isfinite(value):
        raise SearchStopped("j2_variance_nonfinite")
    return value


def distance(lots, reference, marks):
    return sum(
        abs(q - s) * price for q, s, price in zip(lots, reference, marks, strict=True)
    )


def collect(traversal, scale, reference, marks, spool, receipt):
    reference_units = sum(
        q * unit for q, unit in zip(reference, scale.units, strict=True)
    )
    scale.verify(reference, reference_units)
    reference_ok = reference_units <= scale.cash_units
    controls = {}
    seen = 0
    for total, units, lots in traversal.candidates(scale.units):
        scale.verify(lots, units)
        funded = units <= scale.cash_units
        dump((total, units, lots, funded), spool, HIGHEST_PROTOCOL)
        seen += 1
        if not funded:
            receipt["cash_rejected"] += 1
        elif reference_ok:
            key = (total, units)
            rank = (distance(lots, reference, marks), lots)
            if key not in controls or rank < controls[key]:
                controls[key] = rank
    traversal.check_complete()
    if seen != receipt["enumerated_vectors"]:
        raise SearchStopped("j2_spool_mismatch")
    receipt["paired_buckets"] = len(controls)
    return {key: rank[1] for key, rank in controls.items()}, reference_ok


def score_candidates(
    spool,
    scores,
    journal,
    observe,
    scale,
    controls,
    reference_ok,
    marks,
    covariance,
    models,
    receipt,
):
    role_names = tuple(models)
    coefficients = tuple(model.net for model in models.values())
    maxima = dict.fromkeys(role_names, MIN_GAIN)
    control_risk = {}
    reserve_cache = {}
    for total, units, lots, funded in spool_rows(spool):
        if units not in reserve_cache and len(reserve_cache) < 1024:
            reserve_cache[units] = scale.amount(units)
        amount = reserve_cache.get(units)
        if amount is None:
            amount = scale.amount(units)
        key = (total, units)
        control = controls.get(key) if funded else None
        if not funded:
            stage = "cash_rejected"
        elif not reference_ok:
            stage = "reference_unfunded"
            receipt["reference_unfunded"] += 1
        elif lots == control:
            stage = "matched_control"
            receipt["matched_controls"] += 1
        else:
            if key not in control_risk:
                control_risk[key] = variance(control, marks, total, covariance)
            if (
                variance(lots, marks, total, covariance)
                < control_risk[key] - p27.MIN_VARIANCE_IMPROVEMENT
            ):
                stage = "variance_pass"
                receipt["variance_eligible"] += 1
                delta = tuple(q - m for q, m in zip(lots, control, strict=True))
                row = tuple(
                    worst_mask(tuple(q * v for q, v in zip(delta, net, strict=True)))[0]
                    for net in coefficients
                )
                for role, value in zip(role_names, row, strict=True):
                    if value > MIN_GAIN:
                        receipt["positive_candidates"][role] += 1
                        maxima[role] = max(maxima[role], value)
                if any(value > MIN_GAIN for value in row):
                    dump((total, units, lots, row), scores, HIGHEST_PROTOCOL)
            else:
                stage = "variance_rejected"
                receipt["variance_rejected"] += 1
        journal.record(total, amount, lots, funded, control, stage)
        if observe is not None:
            observe(Candidate(total, amount, lots, funded, control, stage))
    if receipt["canonical_rows"] != receipt["enumerated_vectors"]:
        raise SearchStopped("j2_canonical_mismatch")
    return maxima


def winners(scores, maxima, receipt):
    winners_by_role = dict.fromkeys(maxima)
    count = dict.fromkeys(maxima, 0)
    for total, units, lots, row in spool_rows(scores):
        rank = (-total, units, lots)
        for (role, maximum), value in zip(maxima.items(), row, strict=True):
            if value > MIN_GAIN:
                count[role] += 1
                if maximum - value <= MIN_GAIN:
                    best = winners_by_role[role]
                    if best is None or rank < best:
                        winners_by_role[role] = rank
    if count != receipt["positive_candidates"] or any(
        bool(count[role]) != (rank is not None)
        for role, rank in winners_by_role.items()
    ):
        raise SearchStopped("j2_score_spool_mismatch")
    return winners_by_role


def details(
    packages, buys, names, reference, marks, covariance, controls, scale, models
):
    result = {}
    for role, lots in packages.items():
        total = budget(lots, buys)
        units = sum(q * unit for q, unit in zip(lots, scale.units, strict=True))
        control = controls[total, units]
        detail = {
            "buy_lots": dict(zip(names, lots, strict=True)),
            "matched_lots": dict(zip(names, control, strict=True)),
            "total_cents": total,
            "reserve_usd": str(reserve(lots, buys)),
            "distance_to_S_cents": distance(lots, reference, marks),
            "variance": variance(lots, marks, total, covariance),
            "matched_variance": variance(control, marks, total, covariance),
            "limit_conditioned": measure(lots, control, models["J"], names),
            "full_execution": measure(lots, control, models["F"], names),
        }
        if role not in ROLES:
            detail["auxiliary"] = measure(lots, control, models[role], names)
        result[role] = detail
    return result


def evaluate(
    buys,
    cash,
    covariance,
    gated,
    forced,
    *,
    limits=DEFAULT_LIMITS,
    journal=None,
    extra=None,
    observe=None,
):
    """Проверить номинал, кассу, собственные M, фильтр и общие отмены."""
    buys = tuple(buys)
    names = validate_orders(buys, cash)
    marks = tuple(buy.mark_cents for buy in buys)
    reference = tuple(buy.reference_lots for buy in buys)
    target = budget(reference, buys)
    budgets = [
        sum(buy.mark_cents * buy.reference_lots for buy in buys if buy.group == g)
        for g in (0, 1)
    ]
    allowance = target * 2 // 100
    shifts = sum(min(buy.cap, target // buy.mark_cents) + 1 for buy in buys)
    if extra and set(extra).intersection(ROLES):
        raise ValueError("Вспомогательные роли не могут заменить основные")
    models = {"J": gated, "F": forced, **(extra or {})}
    roles = (*ROLES, *(extra or {}))
    receipt = {
        **counters(),
        "status": None,
        "reason": None,
        "complete": False,
        "target_cents": target,
        "allowance_cents": allowance,
        "group_budget_cents": budgets,
        "cash_usd": str(cash),
        "support_shifts": shifts,
        "cash_rejected": 0,
        "reference_unfunded": 0,
        "paired_buckets": 0,
        "matched_controls": 0,
        "variance_rejected": 0,
        "variance_eligible": 0,
        "positive_candidates": dict.fromkeys(models, 0),
        "canonical_version": CANONICAL_VERSION,
        "canonical_sha256": None,
        "canonical_bytes": 0,
        "canonical_rows": 0,
        "selection_arithmetic": "A2-binary64",
        "exact_selection_status": "UNKNOWN",
    }

    def fallback(status, reason, complete=False):
        receipt.update(status=status, reason=reason, complete=complete)
        return dict.fromkeys(roles, reference), receipt

    with localcontext() as context:
        context.prec = 40
        try:
            if target == 0:
                output = Journal(names, journal, receipt)
                receipt["canonical_sha256"] = output.hash.hexdigest()
                return fallback("zero_budget", "zero_reference_buys", complete=True)
            if len(buys) > limits.names:
                return fallback("incomplete", "name_limit")
            if target > limits.target:
                return fallback("incomplete", "target_limit")
            if shifts > limits.shifts:
                return fallback("incomplete", "support_work_limit")
            covariance = validate_models(models, covariance, len(buys))
            traversal = Traversal(buys, target, budgets, allowance, limits, receipt)
            scale = ReserveScale(buys, cash, target)
            receipt["reserve_verification"] = (
                "bounds" if scale.proven else "each_vector"
            )
            with TemporaryFile() as spool, TemporaryFile() as scores:
                try:
                    controls, reference_ok = collect(
                        traversal, scale, reference, marks, spool, receipt
                    )
                except (SearchStopped, ArithmeticError, MemoryError, OSError):
                    save_partial(names, journal, receipt, spool, scale)
                    raise
                output = Journal(names, journal, receipt)
                maxima = score_candidates(
                    spool,
                    scores,
                    output,
                    observe,
                    scale,
                    controls,
                    reference_ok,
                    marks,
                    covariance,
                    models,
                    receipt,
                )
                if (
                    receipt["cash_rejected"]
                    + receipt["reference_unfunded"]
                    + receipt["matched_controls"]
                    + receipt["variance_rejected"]
                    + receipt["variance_eligible"]
                    != receipt["enumerated_vectors"]
                ):
                    raise SearchStopped("j2_stage_mismatch")
                if receipt["cash_rejected"] == receipt["enumerated_vectors"]:
                    receipt["canonical_sha256"] = output.hash.hexdigest()
                    return fallback(
                        "empty_feasible_set", "no_cash_feasible_vector", complete=True
                    )
                if not reference_ok:
                    receipt["canonical_sha256"] = output.hash.hexdigest()
                    return fallback(
                        "reference_unfunded",
                        "reference_reserve_exceeds_cash",
                        complete=True,
                    )
                picked = winners(scores, maxima, receipt)
            packages = {
                role: picked[role][2] if picked[role] else reference for role in models
            }
            packages["S"] = reference
            lots = packages["J"]
            units = sum(q * unit for q, unit in zip(lots, scale.units, strict=True))
            packages["M"] = controls[budget(lots, buys), units]
            result = details(
                packages,
                buys,
                names,
                reference,
                marks,
                covariance,
                controls,
                scale,
                models,
            )
            receipt.update(
                status="selected" if picked["J"] else "no_robust_candidate",
                reason=None if picked["J"] else "no_gated_gap_above_threshold",
                complete=True,
                winners={role: rank is not None for role, rank in picked.items()},
                refusal_probability={
                    "limit_conditioned": dict(zip(names, gated.refusal, strict=True)),
                    "full_execution": dict(zip(names, forced.refusal, strict=True)),
                },
                packages=result,
                canonical_sha256=output.hash.hexdigest(),
            )
            return packages, receipt
        except SearchStopped as error:
            return fallback("incomplete", str(error))
        except (ArithmeticError, MemoryError, OSError) as error:
            receipt["failure_type"] = type(error).__name__
            return fallback("incomplete", "j2_calculation_failed")


def select(
    buys, cash, covariance, gated, forced, *, limits=DEFAULT_LIMITS, journal=None
):
    return evaluate(
        buys, cash, covariance, gated, forced, limits=limits, journal=journal
    )
