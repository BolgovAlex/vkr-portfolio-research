"""Точные границы нарушения лимита годовой потери с внешними деньгами"""

from fractions import Fraction


PAIRS = 49
LIMIT = Fraction(1, 4)
CUTOFFS = {"10": Fraction(13, 18), "20": Fraction(11, 16)}


def minimum_share(worst_var):
    """Минимальная внешняя доля в совокупном начальном капитале"""
    return Fraction(0) if worst_var <= LIMIT else 1 - LIMIT / worst_var


def _max_violations(x, y, den, cutoff):
    """x и y отсортированы от меньшего к большему"""
    barrier = cutoff.numerator * den
    scaled = tuple(cutoff.denominator * a for a in x)
    matched = 0
    for b in reversed(y):
        if scaled[matched] * b < barrier:
            matched += 1
    return matched


def cash(rows):
    """Кортежи худших счетчиков для внешних долей 10% и 20%"""
    highs = {level: [] for level in CUTOFFS}
    for row in rows:
        x, y, den = row["x"], row["y"], row["den"]
        if (
            len(x) != PAIRS or len(y) != PAIRS or type(den) is not int or den <= 0
            or any(type(a) is not int or a <= 0 for sample in (x, y) for a in sample)
        ):
            raise ValueError("Требуются две выборки по 49 положительных целых и целая шкала")
        first, second = sorted(x), sorted(y)
        for level, cutoff in CUTOFFS.items():
            highs[level].append(_max_violations(first, second, den, cutoff))
    return {level: tuple(values) for level, values in highs.items()}
