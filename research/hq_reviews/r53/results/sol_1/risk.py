"""Точное разложение сценарного расхождения и трех худших исходов"""

from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction
from itertools import combinations

from .inputs import JAN, LAST, SCOPE, USD


ZERO = Fraction(0)
PAIRS = (("B", "M"), ("H", "M"), ("B", "H"), ("M", "I"))


def mean(values):
    return sum(values, ZERO) / len(values)


def dot(left, right):
    return sum((a * b for a, b in zip(left, right, strict=True)), ZERO)


def covariance_matrix(rows):
    columns = tuple(zip(*rows, strict=True))
    center = tuple(mean(col) for col in columns)
    deviations = tuple(tuple(value - avg for value in col) for col, avg in zip(columns, center, strict=True))
    result = {}
    for i, col in enumerate(deviations):
        for j in range(i, len(deviations)):
            result[i, j] = result[j, i] = dot(col, deviations[j]) / len(rows)
    return result


def tail_weights(results, count=3):
    boundary = sorted(results)[count - 1]
    below = sum(value < boundary for value in results)
    tied = results.count(boundary)
    mass = Fraction(count - below, tied * count)
    weights = tuple(Fraction(1, count) if value < boundary else mass if value == boundary else ZERO
                    for value in results)
    return boundary, below, tied, weights


def stdev_usd(variance):
    with localcontext(prec=50, rounding=ROUND_HALF_EVEN):
        value = Decimal(variance.numerator) / Decimal(variance.denominator)
        return (value.sqrt() / USD).quantize(Decimal("0.000001"))


def variance_records(key, assets, exposure, covariance, variance):
    size = len(assets)
    terms = {(i, j): exposure[i] * exposure[j] * covariance[i, j] for i, j in covariance}
    diagonal = sum((terms[i, i] for i in range(size)), ZERO)
    contribution = tuple(sum((terms[i, j] for j in range(size)), ZERO) for i in range(size))
    cross = 2 * sum((terms[i, j] for i, j in combinations(range(size), 2)), ZERO)
    assert sum(contribution, ZERO) == diagonal + cross == variance
    rows = [dict(
        **key, security_id=asset.sid, symbol=asset.symbol, active_exposure_micro=exposure[i],
        diagonal_micro2=terms[i, i], cross_allocation_micro2=contribution[i] - terms[i, i],
        contribution_micro2=contribution[i],
        variance_share=contribution[i] / variance if variance else None,
    ) for i, asset in enumerate(assets)]
    pairs = list(combinations(range(size), 2))
    extremes = []
    for sign, select in (("LOWERS", min), ("RAISES", max)):
        i, j = select(pairs, key=terms.__getitem__)
        term = terms[i, j] * 2
        present = term < 0 if sign == "LOWERS" else term > 0
        extremes.append(dict(
            **key, direction=sign, symbol_1=assets[i].symbol if present else None,
            symbol_2=assets[j].symbol if present else None, cross_term_micro2=term if present else None,
        ))
    by_size = sorted((i for i in range(size) if exposure[i]), key=lambda i: (abs(exposure[i]), i))
    small = by_size[:max(1, len(by_size) // 2)]
    selected = max(small, key=lambda i: abs(contribution[i])) if small else None
    gross = sum(map(abs, exposure))
    summary = dict(
        **key, variance_micro2=variance, diagonal_micro2=diagonal, cross_micro2=cross,
        sd_usd=stdev_usd(variance), independent_sd_usd=stdev_usd(diagonal),
        cross_fraction_of_variance=cross / variance if variance else None,
        small_symbol=assets[selected].symbol if selected is not None else None,
        small_active_exposure_micro=exposure[selected] if selected is not None else None,
        small_abs_exposure_share=Fraction(abs(exposure[selected]), gross) if selected is not None else None,
        small_variance_share=contribution[selected] / variance if selected is not None and variance else None,
    )
    return summary, rows, extremes


def calculate(assets, books, scenarios, forecasts):
    names = ("active", "scenarios", "variance", "risk_assets", "risk_pairs", "tail", "tail_contributions")
    tables = {name + ".csv": [] for name in names}
    covariance = {key: covariance_matrix(rows) for key, rows in scenarios.items()}
    actual_returns = tuple(asset.return_at(LAST) for asset in assets)
    jan_returns = tuple(asset.return_at(JAN) for asset in assets)
    for left, right in PAIRS:
        e = tuple(a - b for a, b in zip(books[left].exposures, books[right].exposures, strict=True))
        fee_effect = sum(books[right].fees) - sum(books[left].fees)
        actual = dot(e, actual_returns) + fee_effect
        january = dot(e, jan_returns) + fee_effect
        for (forecast, rounding), rows in scenarios.items():
            key = dict(scope=SCOPE, pair=f"{left}-{right}", forecast=forecast, rounding=rounding)
            results = tuple(dot(e, returns) + fee_effect for returns in rows)
            avg = mean(results)
            variance = mean(tuple((value - avg) ** 2 for value in results))
            lower = sum(value < actual for value in results)
            ties = results.count(actual)
            upper = len(results) - lower - ties
            tables["active.csv"].append(dict(
                **key, mean_micro=avg, variance_micro2=variance, actual_micro=actual, jan_micro=january,
                last_transition_micro=actual - january, negative_share=Fraction(sum(value < 0 for value in results),
                                                                             len(results)),
                scenario_less=lower, scenario_equal=ties, scenario_greater=upper,
                actual_rank_low=lower + 1, actual_rank_high=lower + ties + 1,
            ))
            summary, contributions, strongest_pairs = variance_records(key, assets, e, covariance[forecast, rounding],
                                                                       variance)
            tables["variance.csv"].append(summary)
            tables["risk_assets.csv"].extend(contributions)
            tables["risk_pairs.csv"].extend(strongest_pairs)

            boundary, below, tied, weights = tail_weights(results)
            tail_mean = dot(weights, results)
            tables["tail.csv"].append(dict(
                **key, tail_mean_micro=tail_mean, boundary_micro=boundary, scenario_below=below,
                scenario_tied=tied, tie_weight=Fraction(3 - below, tied * 3), fee_effect_micro=fee_effect,
                actual_micro=actual,
            ))
            for i, (result, weight) in enumerate(zip(results, weights, strict=True)):
                tables["scenarios.csv"].append(dict(**key, scenario_index0=i, result_micro=result, tail_weight=weight))
            columns = tuple(zip(*rows, strict=True))
            tail_values = tuple(exposure * dot(weights, column) for exposure, column in zip(e, columns, strict=True))
            assert sum(tail_values, ZERO) + fee_effect == tail_mean
            for i, asset in enumerate(assets):
                tables["tail_contributions.csv"].append(dict(
                    **key, security_id=asset.sid, symbol=asset.symbol, component="ASSET", active_exposure_micro=e[i],
                    tail_micro=tail_values[i], actual_micro=e[i] * actual_returns[i], jan_micro=e[i] * jan_returns[i],
                    last_transition_micro=e[i] * (actual_returns[i] - jan_returns[i]),
                    actual_return=actual_returns[i], forecast_q50=forecasts[forecast][i][1],
                ))
            tables["tail_contributions.csv"].append(dict(
                **key, security_id=None, symbol=None, component="FEE", active_exposure_micro=None,
                tail_micro=fee_effect, actual_micro=fee_effect, jan_micro=fee_effect, last_transition_micro=0,
                actual_return=None, forecast_q50=None,
            ))
    return tables
