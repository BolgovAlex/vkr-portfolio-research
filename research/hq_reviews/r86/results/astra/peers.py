"""Оценка на одной сессии из предыдущих цен и других текущих закрытий."""

from fractions import Fraction as Q
from typing import NamedTuple

MIN_PEERS = 8


class PeerEstimate(NamedTuple):
    anchor: int | None
    donors: tuple[str, ...]
    middle: Q | None
    cents: Q | None
    reason: str


def median(values):
    """Точная медиана отношений, включая повторы."""
    ordered = sorted(values)
    n = len(ordered)
    if not n:
        raise ValueError("empty median")
    return (ordered[(n-1)//2] + ordered[n//2]) * Q(1, 2)


def _price(value):
    if value is not None and (type(value) is not int or value <= 0):
        raise ValueError("positive integer cents or None")
    return value


def estimate(target, active, previous, current):
    """Один целевой код, одна пара смежных сессий одного окна.

    В previous передается в том числе опорная цена цели. Доступ к
    current[target] не нужен даже при передаче полной строки закрытий.
    """
    codes = tuple(active)
    if len(codes) != len(set(codes)):
        raise ValueError("duplicate active code")
    anchor = _price(previous.get(target))
    ratios = {}
    for code in sorted(codes):
        if code == target:
            continue
        p = _price(previous.get(code))
        c = _price(current.get(code))
        if p is not None and c is not None:
            ratios[code] = Q(c, p)
    donors = tuple(ratios)
    middle = median(ratios.values()) if len(donors) >= MIN_PEERS else None
    missing = []
    if anchor is None:
        missing.append("NO_PREV")
    if middle is None:
        missing.append("FEWER_THAN_8")
    cents = anchor * middle if anchor is not None and middle is not None else None
    return PeerEstimate(anchor, donors, middle, cents, "+".join(missing) or "OK")
