"""Агрегаты для трех вложенных ограничений доли"""

from fractions import Fraction


FIELDS = ("lower_cap", "cut", "start", "peak", "both", "peak_only", "pp1", "pp5", "pp10")
THRESHOLDS = (("pp1", Fraction(1, 100)), ("pp5", Fraction(1, 20)), ("pp10", Fraction(1, 10)))


def limits(rows):
    """Сосчитать строгие изменения и пороги безопасной доли для одной книги"""
    counts = dict.fromkeys(FIELDS, 0)
    for row in rows:
        cap_r, cap_s, cap_d = (row["cap_r"], row["cap_s"], row["cap_d"])
        z_r, z_s, z_d = (row["z_r"], row["z_s"], row["z_d"])
        if any(type(x) not in (int, Fraction) for x in (cap_r, cap_s, cap_d, z_r, z_s, z_d)):
            raise ValueError("Доли и потолки должны быть точными")
        if not (0 < cap_d <= cap_s <= cap_r <= 1 and 0 <= z_d <= z_s <= z_r <= 1):
            raise ValueError("Нарушена вложенность долей или потолков")
        if not (z_r <= cap_r and z_s == min(z_r, cap_s) and z_d == min(z_r, cap_d)):
            raise ValueError("Нарушено ограничение общей доли")

        start, peak, cut = z_s < z_r, z_d < z_s, z_d < z_r
        # Вход уже определил эти признаки по точному знаку производной
        if (start, peak, cut) != (row["cut_s"], row["peak"], row["cut_d"]):
            raise ValueError("Знак строгого сокращения расходится с безопасной долей")

        counts["lower_cap"] += cap_d < cap_r
        counts["cut"] += cut
        counts["start"] += start
        counts["peak"] += peak
        counts["both"] += start and peak
        counts["peak_only"] += peak and not start
        for field, threshold in THRESHOLDS:
            counts[field] += z_r - z_d >= threshold
    return counts
