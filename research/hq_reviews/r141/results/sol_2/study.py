"""Сверка масштаба капитала и разрезы годовых потерь"""

from dataclasses import dataclass
from math import ceil, expm1, fsum, isclose, isfinite, log, log1p

from r141 import feed
from r141.results.sol_2.api import risk


class Invalid(ValueError):
    """Публичный код причины остановки"""


def verify_capital(g, loss):
    """Оконный множитель равен отношению оценок исходного счета"""
    if len(g) < feed.YEAR or len(loss) != len(g) - feed.YEAR + 1:
        raise Invalid("WINDOW_COUNT")
    capital = [1.0]
    for multiplier in g:
        if not isfinite(multiplier) or multiplier <= 0:
            raise Invalid("MONTHLY_MULTIPLIER")
        level = capital[-1] * multiplier
        if not isfinite(level) or level <= 0:
            raise Invalid("CAPITAL_RANGE")
        capital.append(level)
    for i, observed in enumerate(loss):
        relative = capital[i + feed.YEAR] / capital[i]
        if not isfinite(relative) or relative <= 0 or not isclose(
            1 - relative, observed, rel_tol=1e-12, abs_tol=1e-12
        ):
            raise Invalid("CAPITAL_IDENTITY")
    return len(loss)


def validate(panel):
    scope = panel["scope"]
    ready = panel["ready"]
    if (
        len(ready) != feed.N
        or scope["months"] != len(ready)
        or scope["windows"] != len(ready) - feed.YEAR + 1
        or scope["calendar"] != len(ready) // feed.YEAR
        or scope["ready"] != sum(ready)
        or set(panel["books"]) != set(feed.BOOKS)
    ):
        raise Invalid("PANEL_SCOPE")
    checks = 0
    for book in feed.BOOKS:
        b = panel["books"][book]
        if len(b["g"]) != len(ready):
            raise Invalid("ACCOUNT_MONTHS")
        checks += verify_capital(b["g"], b["loss"])
    return checks


def sign(value):
    return "NEGATIVE" if value < 0 else "POSITIVE" if value > 0 else "ZERO"


def metrics(x):
    result = risk(x)
    return dict(windows=result["n"], above_25=result["above"], var_vs_25=sign(result["var"] - feed.LIMIT),
                es_vs_25=sign(result["es"] - feed.LIMIT), any_above=bool(result["above"]))


@dataclass(frozen=True)
class Tail:
    average: float
    terms: tuple
    coefficients: dict
    selected: tuple


def item(values, weights, coefficients):
    terms = tuple(a * w for a, w in zip(values, weights, strict=True))
    selected = tuple(a for a, w in zip(values, weights, strict=True) if w)
    return Tail(fsum(terms), terms, coefficients, selected)


def tails(loss):
    weights = {k: feed.tail(x)[1] for k, x in loss.items()}
    own = {k: item(x, weights[k], {k: weights[k]}) for k, x in loss.items()}
    paired = {}
    for left, right in feed.PAIRS:
        w = weights[right]
        spread = tuple(a - b for a, b in zip(loss[left], loss[right], strict=True))
        paired[left, right] = item(spread, w, {left: w, right: tuple(-a for a in w)})
    return own, paired


def phase_rows(loss):
    for phase in range(feed.YEAR):
        sample = {name: x[phase::feed.YEAR] for name, x in loss.items()}
        own, paired = tails(sample)
        counts = [dict(phase=phase, book=name, **metrics(x)) for name, x in sample.items()]
        signs = [dict(phase=phase, candidate=a, control=b, windows=len(sample[b]),
                      own_sign=sign(own[a].average - own[b].average), paired_sign=sign(paired[a, b].average))
                 for a, b in feed.PAIRS]
        yield counts, signs


def ideal_bound(calendar_years):
    """Односторонняя точная граница при нуле превышений в независимых годах"""
    n = ceil(log(0.05) / log1p(-0.05))
    return dict(calendar_years=calendar_years, required_years=n, additional_years=max(0, n - calendar_years),
                calendar_upper_percent=-100 * expm1(log(0.05) / calendar_years),
                preceding_upper_percent=-100 * expm1(log(0.05) / (n - 1)),
                required_upper_percent=-100 * expm1(log(0.05) / n))
