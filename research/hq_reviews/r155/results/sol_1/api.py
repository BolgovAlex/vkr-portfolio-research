"""Точные границы левого квантиля потери при фиксированных маргиналях"""

from fractions import Fraction
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r155 import feed


def product_cutoffs(x, y, rank):
    """Минимум, максимум и одинаковый ранг для заданного порядкового произведения"""
    feed.require(
        len(x) == len(y) and 1 <= rank <= len(x)
        and all(type(v) is int and v > 0 for sample in (x, y) for v in sample),
        "Положительные целые множители",
    )
    a, b = sorted(x), sorted(y)
    m = rank - 1
    smallest = max(u * v for u, v in zip(a[:rank], reversed(b[:rank]), strict=True))
    largest = min(u * v for u, v in zip(a[m:], reversed(b[m:]), strict=True))
    aligned = a[m] * b[m]
    feed.require(smallest <= aligned <= largest, "Границы произведения")
    return smallest, largest, aligned


def quantiles(rows):
    """По одной книге, значения VaR95 в памяти и в точных долях"""
    low, high, aligned = [], [], []
    for row in rows:
        x, y, den = (row[k] for k in ("x", "y", "den"))
        feed.require(
            len(x) == len(y) == feed.PAIRS and type(den) is int and den > 0,
            "Маргинали и знаменатель",
        )
        # У 49 равных масс левый квантиль потери 95% соответствует третьему произведению
        rank = len(x) // 20 + 1
        smallest, largest, same_rank = product_cutoffs(x, y, rank)
        low.append(Fraction(den - largest, den))
        high.append(Fraction(den - smallest, den))
        aligned.append(Fraction(den - same_rank, den))
    return dict(low=tuple(low), high=tuple(high), aligned=tuple(aligned))
