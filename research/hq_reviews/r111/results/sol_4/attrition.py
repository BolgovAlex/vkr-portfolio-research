"""Диагностика состава и парной хвостовой массы по прошлой матрице."""

from fractions import Fraction
from itertools import combinations
from math import comb, isfinite


def _width(matrix):
    if type(matrix) is not list or not matrix or type(matrix[0]) is not list:
        raise ValueError("STOP требуется непустой список строк")
    width = len(matrix[0])
    for row in matrix:
        if type(row) is not list or len(row) != width:
            raise ValueError("STOP непрямоугольная матрица")
        if any(type(value) is not float or not isfinite(value) or value < -1 for value in row):
            raise ValueError("STOP недопустимое изменение цены")
    return width


def diagnose(matrix, present):
    """Вернуть число и копию столбцов, подтвержденных следующим срезом."""
    width = _width(matrix)
    if type(present) is not list or len(present) != width:
        raise ValueError("STOP несовместимая длина или тип флагов состава")
    if any(flag is not None and (type(flag) is not int or flag not in (0, 1)) for flag in present):
        raise ValueError("STOP флаг состава должен быть 0, 1 или None")
    if None in present:
        return None, None
    keep = [i for i, flag in enumerate(present) if flag == 1]
    return len(keep), [[row[i] for i in keep] for row in matrix]


def _weights(col, k):
    boundary = sorted(col)[k - 1]
    below = sum(value < boundary for value in col)
    tie_weight = Fraction(k - below, col.count(boundary))
    return [1 if value < boundary else tie_weight if value == boundary else 0 for value in col], tie_weight < 1


def pair_profile(matrix, k=6):
    """Точная SYNC-масса по каждой паре при равном делении пограничных совпадений."""
    d = _width(matrix)
    n = len(matrix)
    if type(k) is not int or not 1 <= k <= n:
        raise ValueError("STOP k вне диапазона размеров хвоста")
    weights, ties = [], 0
    for col in zip(*matrix, strict=True):
        w, fractional = _weights(col, k)
        weights.append(w)
        ties += fractional
    pairs = {
        (i, j): sum((x * y for x, y in zip(weights[i], weights[j], strict=True)), Fraction())
        for i, j in combinations(range(d), 2)
    }
    mass = sum(pairs.values(), Fraction())
    denominator = n * comb(d, 2)
    return {
        "columns": d, "rows": n, "fractional_boundary_columns": ties,
        "pair_masses": pairs, "mass": mass, "denominator": denominator,
        "tail": mass / denominator if denominator else None,
    }


def _single_deletions(profile):
    d, n, mass = profile["columns"], profile["rows"], profile["mass"]
    if d < 3:
        return None
    incident = [Fraction()] * d
    for (i, j), amount in profile["pair_masses"].items():
        incident[i] += amount
        incident[j] += amount
    denominator = n * comb(d - 1, 2)
    return [(mass - loss) / denominator for loss in incident]


def measure(matrix, present, k=6):
    """Сравнить исходную и выбывшую группы с равномерным выбором того же размера."""
    kept_count, kept_matrix = diagnose(matrix, present)
    before = pair_profile(matrix, k)
    dropped = before["columns"] - kept_count if kept_count is not None else None
    if kept_matrix is None:
        after = None
    elif dropped == 0:
        after = before
    else:
        after = pair_profile(kept_matrix, k)
    base_tail = before["tail"]
    kept_tail = after["tail"] if after is not None else None
    base_mass, base_den = before["mass"], before["denominator"]
    kept_mass = after["mass"] if after is not None else None
    kept_den = after["denominator"] if after is not None else None
    uniform_mass = base_mass * kept_den / base_den if base_den and kept_den is not None else None
    delta = numerator_effect = denominator_effect = uniform_tail = excess = None
    if kept_tail is not None and kept_mass is not None and base_tail is not None and uniform_mass is not None:
        delta = kept_tail - base_tail
        numerator_effect = (kept_mass - base_mass) / base_den
        denominator_effect = kept_tail - kept_mass / base_den
        uniform_tail = base_tail
        excess = kept_mass - uniform_mass
    return {
        "known": int(kept_matrix is not None), "kept": kept_count, "dropped": dropped,
        "tail_all": base_tail, "tail_kept": kept_tail,
        "mass_all": base_mass, "mass_kept": kept_mass, "den_all": base_den, "den_kept": kept_den,
        "removed_mass": base_mass - kept_mass if kept_mass is not None else None,
        "removed_denominator": base_den - kept_den if kept_den is not None else None,
        "fractional_boundary_cols_all": before["fractional_boundary_columns"],
        "fractional_boundary_cols_kept": after["fractional_boundary_columns"] if after is not None else None,
        "delta": delta, "numerator_effect": numerator_effect, "denominator_effect": denominator_effect,
        "uniform_mass": uniform_mass, "uniform_tail": uniform_tail, "excess_mass_over_uniform": excess,
        "single_tail": _single_deletions(before) if dropped == 1 else None,
    }
