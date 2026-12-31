"""Точная проверка двух готовых годовых квантилей"""

from fractions import Fraction
from pathlib import Path
import sys
from typing import NamedTuple


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r155 import feed


ALPHA = Fraction(19, 20)


class _Case(NamedTuple):
    adj: Fraction
    ind: Fraction
    over_adj: bool
    over_ind: bool
    over_limit: bool
    pass_adj: bool
    pass_ind: bool


def _pinball(q, loss):
    gap = loss - q
    return (ALPHA - (gap < 0)) * gap


def _cases(rows, actual):
    cases = []
    for row, loss in zip(rows, actual, strict=True):
        adj, ind = row["q_adj"], row["q_ind"]
        if not all(isinstance(value, Fraction) for value in (adj, ind, loss)):
            raise TypeError("Квантиль и исход должны быть точными дробями")
        cases.append(_Case(
            _pinball(adj, loss), _pinball(ind, loss),
            loss > adj, loss > ind, loss > feed.LIMIT,
            adj <= feed.LIMIT, ind <= feed.LIMIT,
        ))
    if not cases:
        raise ValueError("Нет годовых исходов")
    return cases


def _metrics(cases):
    n = len(cases)
    adj, ind = (sum((getattr(row, key) for row in cases), Fraction()) / n for key in ("adj", "ind"))
    return dict(
        score_adj=adj, score_ind=ind, delta=ind - adj,
        over_adj=sum(row.over_adj for row in cases),
        over_ind=sum(row.over_ind for row in cases),
        over_limit=sum(row.over_limit for row in cases),
    )


def evaluate(rows, actual):
    """Точные средние потери, контраст независимость минус история и превышения"""
    return _metrics(_cases(rows, actual))
