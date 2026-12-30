"""Точные границы для одиночных и парных событий R112."""

from fractions import Fraction
from math import comb


def counts(bits) -> tuple[int, int, int, int, int, int]:
    """Вернуть known, hit, known_pairs, joint, min_joint, max_joint."""
    if type(bits) is not list or not 2 <= len(bits) <= 16:
        raise ValueError("STOP требуется список из 2..16 индикаторов")
    if any(bit is not None and (type(bit) is not int or bit not in (0, 1)) for bit in bits):
        raise ValueError("STOP индикатор должен быть 0, 1 или None")
    unknown = bits.count(None)
    known, hit = len(bits) - unknown, bits.count(1)
    joint = comb(hit, 2)
    return known, hit, comb(known, 2), joint, joint, comb(hit + unknown, 2)


def shift_bounds(kept, excluded, all_denominator, kept_denominator):
    """Границы разности частот при общем исходе выпуска в обоих наборах."""
    if all_denominator <= 0 or kept_denominator <= 0:
        raise ValueError("STOP для сравнения нужны пары в обоих наборах")
    known_kept, unknown_kept = kept.count(1), kept.count(None)
    known_excluded, unknown_excluded = excluded.count(1), excluded.count(None)
    lower, upper = [], []
    for extra_kept in range(unknown_kept + 1):
        kept_hits = known_kept + extra_kept
        retained = Fraction(comb(kept_hits, 2), kept_denominator)
        all_hits = kept_hits + known_excluded
        lower.append(retained - Fraction(comb(all_hits + unknown_excluded, 2), all_denominator))
        upper.append(retained - Fraction(comb(all_hits, 2), all_denominator))
    return min(lower), max(upper)
