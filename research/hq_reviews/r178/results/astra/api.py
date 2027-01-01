"""Влияние произвольно расположенных полных лет на разность роста R133"""

from bisect import insort
from datetime import date
from fractions import Fraction
from itertools import combinations
from math import comb

from r178 import feed


def _check(series):
    """Проверяем вход до исключений, когда оба счета еще непрерывны"""
    feed.require(isinstance(series, (list, tuple)) and series, "Пустой период")
    previous = None
    for p in series:
        feed.require(
            isinstance(p, feed.Period)
            and isinstance(p.left, feed.Leg) and isinstance(p.right, feed.Leg),
            "Период",
        )
        a, b = p.left, p.right
        feed.require(
            a.book != b.book and isinstance(a.start, str) and isinstance(a.end, str)
            and (a.start, a.end, a.months, a.phase) == (b.start, b.end, b.months, b.phase)
            and type(a.months) is int and a.months in (6, 12)
            and all(isinstance(v, Fraction) and v > 0
                    for v in (a.opening, a.closing, b.opening, b.closing)),
            "Несопоставимые оценки",
        )
        start, end = date.fromisoformat(a.start), date.fromisoformat(a.end)
        feed.require(
            start.month == 12 and end.year == start.year + 1 and end.month == a.months,
            "Граница периода",
        )
        if previous is not None:
            for old, new in ((previous.left, a), (previous.right, b)):
                feed.require(
                    (old.book, old.end, old.closing) == (new.book, new.start, new.opening),
                    "Разрыв счета или повтор года",
                )
        previous = p


def _row(years, months, ratio):
    return dict(k=len(years), years=years.copy(), months=months,
                ratio=feed.exact(ratio), bp=feed.log_bp(ratio))


def free(series) -> dict:
    """Для каждого k находим худший остаток относительно исходного знака"""
    _check(series)
    remaining = feed.total(series)
    direction = feed.sign(remaining)
    months = sum(p.months for p in series)
    years = []
    frontier = [_row(years, months, remaining)]
    loss = reverse = None
    if direction:
        # Положительный итог ослабляют наибольшие отношения, отрицательный - наименьшие
        full = sorted((p for p in series if p.months == 12),
                      key=lambda p: (-direction * p.ratio, p.year))
        for p in full:
            if months == 12:
                break
            remaining /= p.ratio
            months -= 12
            insort(years, p.year)
            frontier.append(_row(years, months, remaining))
            aligned = direction * feed.sign(remaining)
            if loss is None and aligned <= 0:
                loss = len(years)
            if reverse is None and aligned < 0:
                reverse = len(years)
    return dict(base=frontier[0]["ratio"], sign=direction, loss_k=loss,
                reverse_k=reverse, frontier=frontier)


def _money_comparison(series, result):
    """Два порядка исключения на одном и том же числе лет основного окна"""
    k = result["loss_k"]
    if k is None:
        return None

    def gap(p):
        return (p.left.closing - p.left.opening) - (p.right.closing - p.right.opening)

    full = [p for p in series if p.months == 12]
    direction = result["sign"]
    by_cash = sorted(full, key=lambda p: (-direction * gap(p), p.year))[:k]
    by_log = result["frontier"][k]["years"]
    cash_years = sorted(p.year for p in by_cash)
    selected = set(by_log) | set(cash_years)
    rest = tuple(p for p in series if p.year not in cash_years)
    return dict(
        by_log=by_log, by_usd=cash_years,
        remaining_bp_by_usd=feed.log_bp(feed.total(rest)),
        contributions=[
            dict(year=p.year, bp=feed.log_bp(p.ratio), gap_usd=feed.exact(gap(p)))
            for p in full if p.year in selected
        ],
    )


def _minimal_sets(series, result):
    """Все свидетельства на минимальном размере для двух основных сравнений"""
    k = result["loss_k"]
    if k is None:
        return None
    full = [p for p in series if p.months == 12]
    base = feed.total(series)
    return dict(
        possible=comb(len(full), k),
        years=[
            [p.year for p in group]
            for group in combinations(full, k)
            if result["sign"] * feed.sign(base / feed.total(group)) <= 0
        ],
    )


def study() -> dict:
    cases = []
    comparisons = {}
    witnesses = {}
    for pair, horizon, series in feed.cases():
        result = free(series)
        cases.append(dict(pair=pair, horizon=horizon, result=result))
        if horizon == 270 and pair in ("H-M", "B-H"):
            comparisons[pair] = _money_comparison(series, result)
            witnesses[pair] = _minimal_sets(series, result)
    return dict(cases=cases, money_270=comparisons, minimal_sets_270=witnesses)
