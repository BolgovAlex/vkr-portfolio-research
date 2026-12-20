"""Подтвержденные отрезки превышения на календаре торговых сессий."""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Iterable, Sequence
from decimal import Decimal
from fractions import Fraction
from itertools import groupby


OK = "OK"
EXCESS = "EXCESS"
UNKNOWN = "UNKNOWN"


def sign(slack: Decimal | None) -> str:
    if slack is None:
        return UNKNOWN
    return EXCESS if slack < 0 else OK


def union_status(states: Iterable[str]) -> str:
    known = set(states)
    if known - {OK, EXCESS, UNKNOWN}:
        raise ValueError("Неизвестный статус ограничения")
    if EXCESS in known:
        return EXCESS
    return UNKNOWN if UNKNOWN in known else OK


def episodes(
    dates: Sequence[str],
    points: Sequence[tuple[Decimal | None, Decimal | None]],
) -> list[dict]:
    """Вернуть отрицательные отрезки без включения начальной строки в длительность.

    Минимум доли берется по сессиям с положительным известным NAV, их число
    указано в fraction_sessions. Верхняя длительность ограничена окном данных.
    """
    if not dates or len(dates) != len(points) or any(
        day >= following for day, following in zip(dates, dates[1:])
    ):
        raise ValueError("Ожидаются уникальные даты по порядку и точка на каждую дату")

    statuses = [sign(slack) for slack, _ in points]
    ok_days = [i for i, status in enumerate(statuses) if status == OK]
    result = []
    for status, run in groupby(range(1, len(dates)), key=statuses.__getitem__):
        if status != EXCESS:
            continue
        indices = list(run)
        start, last = indices[0], indices[-1]
        preceding = statuses[start - 1]
        lower = len(indices)
        # Возможный мост через UNKNOWN расширяет только верхнюю границу
        insert = bisect_left(ok_days, start)
        left = ok_days[insert - 1] if insert else None
        right = ok_days[insert] if insert < len(ok_days) else None
        possible_start = 1 if left is None else left + 1
        right_edge = len(dates) if right is None else right
        first_ok = dates[right] if right is not None else None
        next_day = dates[last + 1] if last + 1 < len(dates) else None
        exact_recovery = first_ok if right == last + 1 else None

        by_usd = min(indices, key=lambda i: points[i][0])
        known_ratios = []
        for i in indices:
            slack, nav = points[i]
            if nav is not None and nav > 0:
                known_ratios.append((Fraction(slack) / Fraction(nav), i))
        min_ratio, by_ratio = min(known_ratios, default=(None, None))
        start_reason = {
            OK: None,
            UNKNOWN: "unknown_preceding_session",
            EXCESS: "excess_at_window_open",
        }[preceding]
        if next_day is None:
            recovery_reason = "last_window_session_exceeds"
        elif right is None:
            recovery_reason = "no_observed_ok_before_window_end"
        else:
            recovery_reason = None if exact_recovery else "unknown_session_before_observed_ok"

        result.append({
            "start": dates[start],
            "last_excess": dates[last],
            "preceding_date": dates[start - 1],
            "preceding_status": preceding,
            "start_exact": preceding == OK,
            "earliest_possible_start_within_window": dates[possible_start],
            "start_boundary_reason": start_reason,
            "lower_sessions": lower,
            "upper_sessions_within_window": right_edge - possible_start,
            "min_slack_usd": points[by_usd][0],
            "min_slack_usd_date": dates[by_usd],
            "min_slack_fraction": min_ratio,
            "min_slack_fraction_date": dates[by_ratio] if by_ratio is not None else None,
            "fraction_sessions": len(known_ratios),
            "earliest_possible_recovery": next_day,
            "latest_possible_recovery": first_ok,
            "first_observed_ok": first_ok,
            "recovery_exact": exact_recovery,
            "recovery_boundary_reason": recovery_reason,
            "left_censored": left is None,
            "right_censored": right is None,
            "last_window_session": dates[-1],
        })
    return result
