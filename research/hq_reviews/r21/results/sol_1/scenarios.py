"""Историческая матрица R21 в двух численных представлениях N3"""

from bisect import bisect_right
from datetime import date
from decimal import Decimal
from fractions import Fraction
from math import isfinite


NAMES = 16
ROWS = 60
KNOTS = (0.0, 0.05, 0.5, 0.95, 1.0)
MASS = Fraction(1, ROWS)


def _require(condition, where, reason):
    if not condition:
        raise ValueError(f"{where}: {reason}")


def _date(value, where):
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError(f"{where}: ожидается дата ISO") from None
    _require(parsed.isoformat() == value, where, "ожидается дата ISO")
    return parsed


def _binary64(value, where):
    _require(type(value) in (int, float, Decimal, Fraction), where, "ожидается число")
    try:
        result = float(value)
    except (OverflowError, ValueError):
        raise ValueError(f"{where}: значение вне binary64") from None
    _require(isfinite(result), where, "ожидается конечное число")
    return result


def _levels(quantiles, where):
    _require(isinstance(quantiles, list) and len(quantiles) == 3, where, "нужны три квантиля")
    low, middle, high = (_binary64(value, where) for value in quantiles)
    _require(low <= middle <= high, where, "нарушен порядок квантилей")
    levels = (max(-1.0, low - (middle - low) / 6), low, middle, high,
              high + (high - middle) / 6)
    _require(all(map(isfinite, levels)), where, "неконечный уровень хвоста")
    return levels


def _interpolate(rank, levels):
    left = bisect_right(KNOTS, rank) - 1
    level = levels[left]
    if rank == KNOTS[left]:
        return level, level
    slope = (levels[left + 1] - level) / (KNOTS[left + 1] - KNOTS[left])
    delta = rank - KNOTS[left]
    # Наклон, смещение и уровень уже представлены в binary64 по правилу R16
    separate = slope * delta + level
    once = float(Fraction(slope) * Fraction(delta) + Fraction(level))
    return separate, once


def build(document, signal, active_ids):
    """Вернуть порядок выпусков и две матрицы по 60 равновесным строкам"""
    _require(isinstance(document, dict) and document.get("signal") == signal,
             signal, "прогноз относится к другому сигналу")
    as_of = _date(signal, signal)
    ids = document.get("ids")
    _require(isinstance(ids, list) and len(ids) == NAMES
             and all(isinstance(sid, str) and sid for sid in ids)
             and len(set(ids)) == NAMES, signal, "ожидается 16 различных выпусков")
    names = tuple(ids)
    _require(names == tuple(active_ids), signal, "порядок ids не совпадает с активной корзиной")

    try:
        weight = Fraction(document.get("weight"))
    except (TypeError, ValueError, ZeroDivisionError, OverflowError):
        raise ValueError(f"{signal}: некорректная масса ранга") from None
    _require(weight == MASS, signal, "масса строки должна быть 1/60")

    training = document.get("training_dates")
    _require(isinstance(training, list) and training, signal, "не заданы даты обучения")
    dates = [_date(value, f"{signal} training_dates") for value in training]
    last_exit = _date(document.get("last_train_exit"), f"{signal} last_train_exit")
    _require(dates == sorted(set(dates)) and dates[-1] <= last_exit < as_of,
             signal, "завершение обучения должно предшествовать сигналу")

    forecasts = document.get("forecasts")
    history = forecasts.get("history") if isinstance(forecasts, dict) else None
    _require(isinstance(history, list) and len(history) == NAMES,
             signal, "неполный прогноз history")
    levels = [_levels(row, f"{signal} {sid}") for sid, row in zip(names, history, strict=True)]

    ranks, intervals = document.get("ranks"), document.get("intervals")
    _require(isinstance(ranks, list) and isinstance(intervals, list)
             and len(ranks) == len(intervals) == ROWS, signal, "нужно 60 рангов и интервалов")
    matrices = {"separate": [], "once": []}
    previous_start = None
    for index, (rank_row, interval) in enumerate(zip(ranks, intervals, strict=True), start=1):
        where = f"{signal} строка рангов {index}"
        _require(isinstance(interval, list) and len(interval) == 3, where, "неполный интервал")
        start, entry, end = (_date(value, where) for value in interval)
        _require(start < entry < end < as_of, where, "интервал должен предшествовать сигналу")
        _require(previous_start is None or previous_start < start, where, "нарушен порядок интервалов")
        previous_start = start
        _require(isinstance(rank_row, list) and len(rank_row) == NAMES, where, "неполный ранг")
        separate, once = [], []
        for sid, value, column in zip(names, rank_row, levels, strict=True):
            cell = f"{where} {sid}"
            rank = _binary64(value, cell)
            _require(0 < rank < 1, cell, "ранг вне интервала (0, 1)")
            try:
                first, second = _interpolate(rank, column)
            except (OverflowError, ValueError):
                raise ValueError(f"{cell}: интерполяция вне binary64") from None
            _require(isfinite(first) and isfinite(second) and min(first, second) >= -1,
                     cell, "сценарная доходность вне принятой модели")
            separate.append(first)
            once.append(second)
        matrices["separate"].append(separate)
        matrices["once"].append(once)
    return names, matrices
