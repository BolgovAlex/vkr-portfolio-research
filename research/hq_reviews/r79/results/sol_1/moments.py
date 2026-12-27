"""Точные моменты выданных binary64 и разложение риска корзины"""

from dataclasses import dataclass
from fractions import Fraction as F
from math import isqrt

from sources import MODES, Matrix


BP = 10_000
WEIGHT_DENOMINATOR = 20
SQRT_SCALE = 10**30


@dataclass(frozen=True)
class Moments:
    mean_num: tuple[int, ...]
    mean_denom: int
    covariance_num: tuple[tuple[int, ...], ...]
    covariance_denom: int
    scenario_returns: tuple[F, ...]
    mean_bp: F
    var_bp2: F
    diagonal_bp2: F
    off_diagonal_bp2: F


def calculate(matrix: Matrix) -> Moments:
    ratios = tuple(tuple(value.as_integer_ratio() for value in row) for row in matrix.rows)
    denominator = max(d for row in ratios for _, d in row)
    integers = tuple(tuple(n * (denominator // d) for n, d in row) for row in ratios)
    count = len(integers)
    columns = tuple(zip(*integers, strict=True))
    totals = tuple(sum(column) for column in columns)
    size = len(columns)
    cov = [[0] * size for _ in columns]
    for i, left in enumerate(columns):
        for j in range(i, size):
            product_sum = sum(a * b for a, b in zip(left, columns[j], strict=True))
            cov[i][j] = cov[j][i] = count * product_sum - totals[i] * totals[j]

    mean_denom = count * denominator
    cov_denom = mean_denom**2
    factor = F(BP**2, WEIGHT_DENOMINATOR**2 * cov_denom)
    diagonal = factor * sum(cov[i][i] for i in range(size))
    off_diagonal = 2 * factor * sum(cov[i][j] for i in range(size) for j in range(i + 1, size))
    scenario_returns = tuple(F(sum(row), WEIGHT_DENOMINATOR * denominator) for row in integers)
    mean = sum(scenario_returns, F()) / count
    variance = BP**2 * sum(((value - mean)**2 for value in scenario_returns), F()) / count
    if mean != F(sum(totals), mean_denom * WEIGHT_DENOMINATOR) or variance != diagonal + off_diagonal:
        raise ArithmeticError("Ковариации расходятся с прямыми сценарными моментами корзины")
    return Moments(totals, mean_denom, tuple(tuple(row) for row in cov), cov_denom, scenario_returns,
                   BP * mean, variance, diagonal, off_diagonal)


def classify(mean: F | int, variance: F | int) -> str:
    if mean == variance == 0:
        return "EQUAL"
    if mean >= 0 and variance <= 0:
        return "B_STRICT" if mean > 0 and variance < 0 else "B_WEAK"
    if mean <= 0 and variance >= 0:
        return "H_STRICT" if mean < 0 and variance > 0 else "H_WEAK"
    return "TRADEOFF_HIGHER_MEAN" if mean > 0 else "TRADEOFF_LOWER_MEAN"


def sign(value: F) -> int:
    return (value > 0) - (value < 0)


def sqrt_interval(value: F) -> tuple[F, F]:
    scaled = value.numerator * SQRT_SCALE**2
    low = isqrt(scaled // value.denominator)
    high = low if low**2 * value.denominator == scaled else low + 1
    return F(low, SQRT_SCALE), F(high, SQRT_SCALE)


def volatility_change(history: F, boosted: F) -> tuple[tuple[F, F], tuple[F, F], tuple[F, F]]:
    h_low, h_high = sqrt_interval(history)
    b_low, b_high = sqrt_interval(boosted)
    if history == boosted:
        delta = F(), F()
    else:
        delta = b_low - h_high, b_high - h_low
    return (h_low, h_high), (b_low, b_high), delta


def variance_terms(ids, history: Moments, boosted: Moments):
    rows = []
    for i, first in enumerate(ids):
        for j in range(i, len(ids)):
            multiplier = F(BP**2 * (1 if i == j else 2), WEIGHT_DENOMINATOR**2)
            h = multiplier * F(history.covariance_num[i][j], history.covariance_denom)
            b = multiplier * F(boosted.covariance_num[i][j], boosted.covariance_denom)
            rows.append(dict(kind="own" if i == j else "pair", first=first, second=ids[j],
                             history_bp2=h, boosted_bp2=b, change_bp2=b - h))
    if sum(row["change_bp2"] for row in rows) != boosted.var_bp2 - history.var_bp2:
        raise ArithmeticError("Слагаемые B−H расходятся с прямой разностью дисперсии")
    return rows


def leaders(rows, field):
    pairs = [row for row in rows if row["kind"] == "pair"]
    maximum = max(abs(row[field]) for row in pairs)
    return [dict(first=row["first"], second=row["second"], contribution_bp2=row[field])
            for row in pairs if maximum and abs(row[field]) == maximum]


def compare(history, boosted, terms):
    d_mean = boosted.mean_bp - history.mean_bp
    d_var = boosted.var_bp2 - history.var_bp2
    d_diag = boosted.diagonal_bp2 - history.diagonal_bp2
    s_var, s_diag = sign(d_var), sign(d_diag)
    vol_h, vol_b, delta = volatility_change(history.var_bp2, boosted.var_bp2)
    dependence = "OPPOSITE" if s_var * s_diag < 0 else "EQUALITY_CHANGE" if s_var != s_diag else "SAME"
    return dict(
        status="OK", class_full=classify(d_mean, d_var), class_diagonal=classify(d_mean, d_diag),
        mean_history_bp=history.mean_bp, mean_boosted_bp=boosted.mean_bp, delta_mean_bp=d_mean,
        var_history_bp2=history.var_bp2, var_boosted_bp2=boosted.var_bp2, delta_var_bp2=d_var,
        diagonal_history_bp2=history.diagonal_bp2, diagonal_boosted_bp2=boosted.diagonal_bp2, delta_diagonal_bp2=d_diag,
        off_history_bp2=history.off_diagonal_bp2, off_boosted_bp2=boosted.off_diagonal_bp2,
        delta_off_bp2=boosted.off_diagonal_bp2 - history.off_diagonal_bp2,
        mean_sign=sign(d_mean), variance_sign=s_var, diagonal_sign=s_diag, covariance_dependence=dependence,
        volatility_history_bounds_bp=vol_h, volatility_boosted_bounds_bp=vol_b, delta_volatility_bounds_bp=delta,
        leading_pairs={key: leaders(terms, key) for key in ("history_bp2", "boosted_bp2", "change_bp2")},
    )


def analyze_signal(key, panel):
    source = panel[key]
    forecasts = {index: calculate(matrix) for index, matrix in source.matrices.items()}
    comparisons, terms = {}, {}
    for mode in MODES:
        history, boosted = forecasts.get(("history", mode)), forecasts.get(("boosted_market", mode))
        if history is None or boosted is None:
            comparisons[mode] = dict(status="UNKNOWN", reason="Нет пары сопоставимых матриц")
            continue
        terms[mode] = variance_terms(source.ids, history, boosted)
        comparisons[mode] = compare(history, boosted, terms[mode])
    return forecasts, comparisons, terms
