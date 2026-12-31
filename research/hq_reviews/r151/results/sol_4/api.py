"""Последний допустимый целый пакет при неизменных продажах"""

from fractions import Fraction as Q
from typing import NamedTuple


ZERO = Q(0)


class Boundary(NamedTuple):
    status: str
    n: tuple[int, ...] | None
    original_failed: tuple[str, ...]
    zero_failed: tuple[str, ...]
    next_scale: Q | None


def _search(row, arm, d):
    from r151 import feed

    if arm not in feed.ARMS:
        raise ValueError("Ожидается K или J")
    target = row["plans"][arm]["n"]
    held = row["m"]
    buys = tuple(
        (i, n - m) for i, (n, m) in enumerate(zip(target, held, strict=True)) if n > m
    )

    def failed(n):
        scores = feed.scores(row, n, d, short=True)
        return tuple(key for key in feed.CHECKS if scores[key] < 0)

    original_failed = failed(target)
    if not original_failed:
        return Boundary("KEEP", target, (), (), None)
    if not buys:
        return Boundary("STOP", None, original_failed, original_failed, None)

    last = feed.scale(row, target, ZERO)
    zero_failed = failed(last)
    if zero_failed:
        return Boundary("STOP", None, original_failed, zero_failed, None)

    # Соседние различные пороги j/b разделены как минимум на 1 / max(b)²
    size = max(b for _, b in buys) ** 2
    left, right = 0, size
    while right - left > 1:
        mid = (left + right) // 2
        trial = feed.scale(row, target, Q(mid, size))
        if failed(trial):
            right = mid
        else:
            left, last = mid, trial

    next_scale = min(Q(last[i] - held[i] + 1, b) for i, b in buys)
    return Boundary("TRIM", last, original_failed, (), next_scale)


def frontier(row, arm, d):
    """KEEP, TRIM или STOP для заданного диапазона стоимости замороженных бумаг"""
    result = _search(row, arm, d)
    return dict(status=result.status, n=result.n)
