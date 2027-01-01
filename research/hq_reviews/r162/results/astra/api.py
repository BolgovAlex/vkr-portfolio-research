"""Первые бюджеты смены порядка на общих календарях R162"""

from math import fsum
from r162 import feed


def _sign(d):
    return 1 if d > feed.TIE else -1 if d < -feed.TIE else 0


def _first(base, effects):
    sign = _sign(base)
    lost = reversed_at = None
    if sign:
        # После ориентации пары на исходного лидера ухудшения всегда отрицательны
        bad = sorted(sign * value for value in effects if sign * value < 0)
        for k in range(1, len(bad) + 1):
            margin = fsum([abs(base), *bad[:k]])
            if lost is None and margin <= feed.TIE:
                lost = k
            if margin < -feed.TIE:
                reversed_at = k
                break
    return dict(base_sign=sign, lost=lost, reversed=reversed_at)


def thresholds(rows) -> dict:
    """Для каждой пары допускается любой один общий набор до k дорогих месяцев"""
    return {
        f"{f}/{s}": {
            pair: _first(feed.gap(rows, pair, f, s), feed.effects(rows, pair, f, s))
            for pair in feed.PAIRS
        }
        for f, s in feed.GRID
    }
