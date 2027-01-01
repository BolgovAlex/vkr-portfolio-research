"""Целый портфель с общим пределом потери роста по двум прогнозам"""

from fractions import Fraction
from math import log1p, prod
from pathlib import Path
import sys
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r160 import feed


class _Point(NamedTuple):
    q: tuple
    turn: int
    h: int
    b: int


def _score(s, p):
    return _Point(p.q, p.turn, prod(feed.wealth(s, p, "H")), prod(feed.wealth(s, p, "B")))


def _bp(top, base):
    # Логарифм нужен только для отображения уже принятого решения
    return 10000 * log1p((top - base) / base) / 12


def _select(points) -> dict:
    if not points:
        return dict(status="EMPTY", feasible=0, within=0, h=None, b=None,
                    minimax=None, q=None, delta_bp=None, ratio=None,
                    loss_h_bp=None, loss_b_bp=None, turn=None)

    opt_h = min(points, key=lambda p: (-p.h, p.turn, p.q))
    opt_b = min(points, key=lambda p: (-p.b, p.turn, p.q))
    within = 0
    best = cheapest = chosen = None
    for p in points:
        # Из двух отношений сокращаем только большее
        if opt_h.h * p.b >= opt_b.b * p.h:
            r = Fraction(opt_h.h, p.h)
        else:
            r = Fraction(opt_b.b, p.b)
        if best is None or (r, p.turn, p.q) < best:
            best = (r, p.turn, p.q)
        if 200 * r.numerator <= 201 * r.denominator:
            within += 1
            if cheapest is None or (p.turn, r, p.q) < cheapest:
                cheapest = (p.turn, r, p.q)
                chosen = p

    assert best is not None
    r, _, witness = best
    ratio = (r.numerator, r.denominator)
    return dict(
        status="PLAN" if chosen else "CONFLICT",
        feasible=len(points),
        within=within,
        h=opt_h.q,
        b=opt_b.q,
        minimax=witness,
        q=chosen.q if chosen else None,
        delta_bp=_bp(*ratio),
        ratio=ratio,
        loss_h_bp=_bp(opt_h.h, chosen.h) if chosen else None,
        loss_b_bp=_bp(opt_b.b, chosen.b) if chosen else None,
        turn=chosen.turn if chosen else None,
    )


def _missing(value):
    return value is None or (type(value) is tuple and any(_missing(v) for v in value))


def choose(s) -> dict:
    """Решение на текущем сигнале, без чтения исполнения или следующего шага"""
    if s is None or (isinstance(s, feed.Book) and any(map(_missing, vars(s).values()))):
        raise ValueError("UNKNOWN неполное состояние")
    return _select([_score(s, p) for p in feed.feasible(s)])
