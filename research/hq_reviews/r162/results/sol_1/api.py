"""Достигаемые границы при общем и раздельных календарях R162"""

from dataclasses import dataclass
from math import fsum
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r162 import feed


@dataclass(frozen=True)
class _Edge:
    left_dates: tuple
    right_dates: tuple
    left_effect: tuple
    right_effect: tuple
    shift: tuple
    levels: tuple

    @property
    def value(self):
        return fsum(self.levels)


def _one_side(values, k, low):
    direction = 1 if low else -1
    order = sorted(range(len(values)), key=lambda t: direction * values[t])
    return tuple(sorted(t for t in order[:k] if direction * values[t] < 0))


def _effect(rows, book, fee, slip):
    return tuple(row["books"][book]["points"][fee, slip]["z"] for row in rows)


def _pair_edges(rows, pair, fee, slip, k):
    left, right = pair
    z_left, z_right = (_effect(rows, book, fee, slip) for book in pair)
    base = tuple(a - b for a, b in zip(
        feed.logs(rows, left, fee, slip), feed.logs(rows, right, fee, slip), strict=True
    ))
    calendars = {"base": ((), ())}
    for side in ("low", "high"):
        common = feed.calendar(rows, pair, fee, slip, k, side)
        calendars[side] = (common, common)
        calendars["independent_" + side] = (
            _one_side(z_left, k, side == "low"),
            _one_side(z_right, k, side == "high"),
        )

    result = {}
    for key, (ld, rd) in calendars.items():
        lset, rset = set(ld), set(rd)
        ls = tuple(z if t in lset else 0.0 for t, z in enumerate(z_left))
        rs = tuple(z if t in rset else 0.0 for t, z in enumerate(z_right))
        shift = tuple(a - b for a, b in zip(ls, rs, strict=True))
        level = tuple(a + b for a, b in zip(base, shift, strict=True))
        edge = _Edge(ld, rd, ls, rs, shift, level)
        direct = fsum(a - b for a, b in zip(
            feed.logs(rows, left, fee, slip, ld),
            feed.logs(rows, right, fee, slip, rd),
            strict=True,
        ))
        feed.require(abs(edge.value - direct) <= feed.EPS, "Накопление по календарю")
        result[key] = edge
    ordered = ("independent_low", "low", "base", "high", "independent_high")
    feed.require(all(result[a].value <= result[b].value + feed.EPS
                     for a, b in zip(ordered, ordered[1:])), "Вложение границ")
    return result


def _all_edges(rows):
    k = min(feed.K, len(rows))
    return {
        f"{fee}/{slip}": {pair: _pair_edges(rows, pair, fee, slip, k) for pair in feed.PAIRS}
        for fee, slip in feed.GRID
    }


def bounds(rows):
    """Вернуть все D в натуральных логарифмах, без публичного подавления"""
    return {
        mode: {pair: {key: edge.value for key, edge in group.items()}
               for pair, group in pairs.items()}
        for mode, pairs in _all_edges(tuple(rows)).items()
    }
