"""Годовые вклады R133 по допуску к выбору бумаг"""

from decimal import Decimal, localcontext
from fractions import Fraction

from r178 import feed

GROUPS = ("full", "mixed", "cash", "partial")


def _mean_bp(legs, field):
    values = [getattr(leg, field) for leg in legs]
    if not values or any(value is None for value in values):
        return None
    feed.require(all(value >= 0 for value in values), "Отрицательный расход или объем")
    mean = sum(
        Fraction(value) / leg.opening for value, leg in zip(values, legs, strict=True)
    ) * 10_000 / len(legs)
    with localcontext() as context:
        context.prec = 60
        return format(Decimal(mean.numerator) / mean.denominator, ".8f")


def _book(legs):
    annual = [leg for leg in legs if leg.months == 12]
    return dict(
        active=sum(leg.active for leg in legs),
        fee_bp=_mean_bp(annual, "fees"),
        exit_bp=_mean_bp(annual, "exits"),
    )


def _summary(periods):
    ratio = feed.total(periods) if periods else None
    return dict(
        years=[p.year for p in periods],
        months=sum(p.months for p in periods),
        ready=sum(p.left.ready for p in periods),
        ratio=feed.exact(ratio) if ratio is not None else None,
        bp=feed.log_bp(ratio) if ratio is not None else None,
        left=_book([p.left for p in periods]),
        right=_book([p.right for p in periods]),
    )


def participation(series):
    """Разложить отношение роста по полноте года и допуску"""
    groups = {name: [] for name in GROUPS}
    years = set()
    for period in series:
        feed.require(isinstance(period, feed.Period), "Годовой период")
        left, right = period.left, period.right
        months, ready = period.months, left.ready
        feed.require(
            0 < months <= 12 and 0 <= ready <= months
            and (left.start, left.end, months, ready) == (
                right.start, right.end, right.months, right.ready
            )
            and all(
                0 <= leg.active <= months and min(leg.opening, leg.closing) > 0
                for leg in (left, right)
            )
            and period.year not in years,
            "Несопоставимый годовой период",
        )
        years.add(period.year)
        if months < 12:
            key = "partial"
        elif ready == 12:
            key = "full"
        elif ready == 0:
            key = "cash"
        else:
            key = "mixed"
        groups[key].append(period)
    return {key: _summary(periods) for key, periods in groups.items()}


def study():
    """Восемнадцать разложений и годовые наблюдения вокруг переходов в деньги"""
    cases = []
    transitions = {}
    for pair, horizon, series in feed.cases():
        cases.append(
            dict(pair=pair, horizon=horizon, phase=series[-1].left.phase, result=participation(series))
        )
        if horizon == 270:
            for period in series:
                if period.months == 12 and period.left.ready < 12:
                    books = transitions.setdefault(period.year, {})
                    for leg in (period.left, period.right):
                        books[leg.book] = leg
    transition_years = [
        dict(
            year=year,
            ready=books[feed.BOOKS[0]].ready,
            books={
                book: dict(_book([books[book]]), zero_return=books[book].factor == 1)
                for book in feed.BOOKS
            },
        )
        for year, books in sorted(transitions.items())
    ]
    return dict(cases=cases, transition_years=transition_years)
