"""Рост по худшей связи и риск для противоположных рангов"""

from fractions import Fraction

from r156 import feed


def _optimum(diff, den):
    """Точный тип максимума, включая выбор нуля при постоянной цели"""
    if feed.sign_at(diff, den, feed.ZERO) <= 0:
        return "zero"
    if feed.sign_at(diff, den, feed.ONE) >= 0:
        return "full"
    return "inside"


def _shrinks(diff, den, old, new):
    return new < old and feed.sign_at(diff, den, new) > 0


def _reverse_var(diff, den):
    # Потеря равна минус приращению. Берем левый квантиль потери
    return Fraction(-sorted(diff)[len(diff) // 20], den)


def growth(rows) -> dict:
    """Счетчики по одной книге без доступа к последующим исходам"""
    counts = dict(zero=0, inside=0, full=0, shrunk=0, reverse_low=0, false_pass=0)
    for row in rows:
        diff, den = row["diff"], row["den"]
        feed.require(type(den) is int and den > 0 and len(diff) > 0
                     and all(type(v) is int and v > -den for v in diff), "Капитал")
        q_i, q_r = row["q_ind"], row["q_max"]
        reverse = _reverse_var(diff, den)
        feed.require(isinstance(q_i, Fraction) and isinstance(q_r, Fraction)
                     and max(q_i, reverse) <= q_r < 1, "Граница риска")
        u, v = feed.cap(q_i), feed.cap(q_r)
        counts[_optimum(diff, den)] += 1
        counts["shrunk"] += _shrinks(diff, den, u, v)
        counts["reverse_low"] += reverse < q_r
        counts["false_pass"] += reverse <= feed.LIMIT < q_r
    return counts
