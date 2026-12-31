"""Точный расчет по фиксированным долям и отдельным архивным версиям"""

from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from fractions import Fraction

VERSIONS = ("snapshot", "s03", "yahoo_long", "fnspid", "kibot", "yahoo", "s02")
SERIES = ("snapshot", "s02")
END = date(2021, 12, 31)
ZERO = Fraction(0)
ONE = Fraction(1)


def _mapping(value, name):
    if not isinstance(value, Mapping):
        raise ValueError(f"{name}: нужен словарь")
    return value


def _date(value, name):
    try:
        day = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name}: нужна дата ISO") from None
    if day.isoformat() != value or day > END:
        raise ValueError(f"{name}: дата вне формата или допуска R129")
    return day


def _validate_pair(signal, outcome):
    start = _date(signal.get("day"), "signal.day")
    outcome_start = _date(outcome.get("start"), "outcome.start")
    end = _date(outcome.get("day"), "outcome.day")
    month_gap = (end.year - start.year) * 12 + end.month - start.month
    if outcome_start != start or month_gap != 1:
        raise ValueError("outcome: нужна соседняя пара с началом на сигнале")


def _number(value, name):
    if isinstance(value, Fraction):
        return value
    if type(value) not in (int, float, str, Decimal):
        raise ValueError(f"{name}: нужно конечное число")
    try:
        return Fraction(str(value))
    except (ValueError, ZeroDivisionError, OverflowError):
        raise ValueError(f"{name}: нужно конечное число") from None


def _sign(value):
    return int(value > 0) - int(value < 0)


def _scaled_result(equity, observed, exit_unknown, known_contribution):
    unknown = equity - observed
    scenario_defined = observed > 0 or equity == 0
    return {
        "known_weight": observed,
        "unknown_weight": unknown,
        "exit_unknown_weight": exit_unknown,
        "known_contribution": known_contribution,
        "exact": known_contribution if unknown == 0 else None,
        "flat": known_contribution if scenario_defined else None,
        "exit_loss": known_contribution - exit_unknown if scenario_defined else None,
    }


def evaluate(signal, weights, outcome):
    """Оценить месяц по исходным весам, сохранив вес пропусков и кассы"""
    signal = _mapping(signal, "signal")
    outcome = _mapping(outcome, "outcome")
    _validate_pair(signal, outcome)
    members = _mapping(signal.get("members"), "signal.members")
    weights = _mapping(weights, "weights")
    rows = _mapping(outcome.get("rows"), "outcome.rows")
    if set(members) != set(weights) or set(members) != set(rows):
        raise ValueError("signal, weights и outcome должны иметь один исходный состав")

    equity = covered = positive_lower = positive_upper = ZERO
    observed = dict.fromkeys(SERIES, ZERO)
    exit_unknown = dict.fromkeys(SERIES, ZERO)
    contributions = dict.fromkeys(SERIES, ZERO)
    for ticker in members:
        if not isinstance(ticker, str) or not ticker.strip():
            raise ValueError("signal.members: нужна непустая метка")
        weight = _number(weights[ticker], "weights")
        if weight < 0:
            raise ValueError("weights: отрицательная доля")
        equity += weight
        row = _mapping(rows[ticker], "outcome.rows")
        leaving = row.get("leaving")
        if type(leaving) is not bool:
            raise ValueError("outcome.leaving: нужен признак выхода")
        values = _mapping(row.get("values"), "outcome.values")
        if set(values) != set(VERSIONS):
            raise ValueError("outcome.values: нужен полный перечень версий")

        known = {
            version: _number(value, f"outcome.values.{version}")
            for version, value in values.items() if value is not None
        }
        signs = {_sign(value) for value in known.values()}
        if signs:
            covered += weight
        if signs == {1}:
            positive_lower += weight
        if signs == {1} or len(signs) != 1:
            positive_upper += weight

        for version in SERIES:
            if version in known:
                observed[version] += weight
                contributions[version] += weight * known[version]
            elif leaving:
                exit_unknown[version] += weight

    if equity > ONE:
        raise ValueError("weights: общая доля больше единицы")

    results = {
        version: _scaled_result(
            equity, observed[version], exit_unknown[version], contributions[version]
        )
        for version in SERIES
    }
    results["coverage"] = {
        "any_weight": covered,
        "positive_lower": positive_lower,
        "positive_upper": positive_upper,
    }
    return results
