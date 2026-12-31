"""Парные разности годовых потерь на собственных и общих хвостах"""

from math import fsum

from r141 import feed


def compare(x, y):
    """Доли капитала, знак потерь кандидата относительно контроля"""
    if len(x) != len(y):
        raise ValueError("Для сравнения нужны одни и те же окна")
    _, wx = feed.tail(x)
    _, wy = feed.tail(y)
    diff = tuple(a - b for a, b in zip(x, y, strict=True))
    return dict(
        own=feed.average(x, wx) - feed.average(y, wy),
        paired=feed.average(diff, wy),
        reverse=feed.average(diff, wx),
        overlap=fsum(map(min, wx, wy)),
    )
