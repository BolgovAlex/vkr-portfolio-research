"""Парный выигрыш смеси прогнозов на заданных позициях R168"""

from collections import Counter
from math import fsum

import numpy as np

from r168 import feed
from r168.results.astra.support import publish

FIELDS = ("gain", "pure", "diversity", "vs_b")


def _integrals(h, b, y):
    """Три CRPS и четверть квадрата расстояния между функциями распределения"""
    n = len(h)
    feed.require(n > 0 and n == len(b), "STOP - размеры законов")
    left, right = Counter(h), Counter(b)
    knots = sorted(left.keys() | right.keys() | {y})
    ih = ib = 0
    pieces = []
    for z, end in zip(knots, knots[1:]):
        ih += left[z]
        ib += right[z]
        obs = n if y <= z else 0
        a, c = ih - obs, ib - obs
        unit = (end - z) / (4 * n * n)
        pieces.append((unit * 4 * a**2, unit * 4 * c**2,
                       unit * (a + c)**2, unit * (ih - ib)**2))
    return tuple(fsum(part[j] for part in pieces) for j in range(4))


def _month(entry):
    """Месячные разности в исходных долях, комиссия уже учтена"""
    laws, y = entry["samples"], entry["y"]
    h, b, mix = (laws[k] for k in ("H", "B", "MIX"))
    feed.require(Counter(mix) == Counter(h) + Counter(b), "STOP - кратности MIX")
    ch, cb, cm = (feed.crps(v, y) for v in (h, b, mix))
    ih, ib, im, diversity = _integrals(h, b, y)
    feed.require(
        max(abs(ch - ih), abs(cb - ib), abs(cm - im)) <= feed.EPS,
        "STOP - интегральная проверка CRPS",
    )
    gain, pure, vs_b = ch - cm, ch - cb, cb - cm
    feed.require(
        diversity >= 0
        and abs(gain - pure / 2 - diversity) <= feed.EPS
        and abs(vs_b + pure / 2 - diversity) <= feed.EPS,
        "STOP - разложение смеси",
    )
    return dict(gain=gain, pure=pure, diversity=diversity, vs_b=vs_b)


def distribution(rows) -> dict:
    """Один основной критерий на M, прочие книги только для диагностики"""
    active = [r for r in rows if r["ready"]]
    feed.require(
        len(rows) == 270 and len(active) == 205 and len({r["day"] for r in rows}) == len(rows),
        "STOP - календарь и повторения",
    )
    events = sum(int(r["books"]["M"]["y"] <= -0.05) for r in active)
    series = {}
    for book in feed.BOOKS:
        months = [_month(r["books"][book]) for r in active]
        series[book] = {key: np.array([m[key] for m in months]) for key in FIELDS}

    gains = iter(series["M"]["gain"])
    values = [float(next(gains)) if r["ready"] else None for r in rows]
    books, blocks, decision = publish(series, values)
    return dict(calendar=len(rows), active=len(active), events=events,
                blocks=blocks, decision=decision, books=books)
