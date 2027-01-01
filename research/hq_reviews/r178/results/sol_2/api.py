"""Годовое окно сравнения и полные пятилетки R178"""

from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction

from r178 import feed


def _calendar(series):
    try:
        periods = tuple(series)
    except TypeError:
        raise ValueError("Годовые отрезки") from None
    feed.require(bool(periods), "Пустая история")
    previous = None
    for i, period in enumerate(periods):
        feed.require(
            isinstance(period, feed.Period)
            and isinstance(period.left, feed.Leg) and isinstance(period.right, feed.Leg),
            "Годовая строка",
        )
        left, right = period.left, period.right
        feed.require(
            left.book != right.book and (left.start, left.end, left.months, left.phase)
            == (right.start, right.end, right.months, right.phase)
            and type(left.months) is type(right.months) is int
            and left.phase in ("STRICT", "FLAT")
            and all(isinstance(value, Fraction) and value > 0
                    for value in (left.opening, left.closing, right.opening, right.closing)),
            "Сопоставимость календаря и капиталов",
        )
        feed.require(isinstance(left.start, str) and isinstance(left.end, str), "Даты оценок")
        start, end = date.fromisoformat(left.start), date.fromisoformat(left.end)
        feed.require(
            (start.year + 1, start.month) == (end.year, 12) and end.month == left.months
            and (left.months == 12 or left.months == 6 and i == len(periods) - 1),
            "Годовой отрезок",
        )
        if previous is not None:
            feed.require(
                (left.book, right.book) == (previous.left.book, previous.right.book)
                and left.start == previous.left.end and right.start == previous.right.end
                and left.opening == previous.left.closing and right.opening == previous.right.closing
                and (previous.left.phase, left.phase) != ("FLAT", "STRICT"),
                "Разрыв годового переноса",
            )
        previous = period
    return periods


def _decimal(value):
    return Decimal(value.numerator) / Decimal(value.denominator)


def _leg(first, last, months):
    g = last.closing / first.opening
    with localcontext() as ctx:
        ctx.prec = 60
        cagr = (_decimal(g).ln() * 12 / months).exp() - 1
        return dict(
            book=first.book,
            opening_usd=format(_decimal(first.opening), "f"),
            closing_usd=format(_decimal(last.closing), "f"),
            cagr=format(cagr, "f"),
        )


def _phase(periods):
    return "FLAT" if any(p.left.phase == "FLAT" for p in periods) else "STRICT"


def _report(periods):
    first, last = periods[0], periods[-1]
    months = sum(p.months for p in periods)
    ratio = feed.total(periods)
    left_factor = last.left.closing / first.left.opening
    right_factor = last.right.closing / first.right.opening
    feed.require(left_factor / right_factor == ratio, "Связь вкладов и границ")
    return dict(
        start=first.left.start, end=last.left.end, months=months, phase=_phase(periods),
        ratio=feed.exact(ratio), bp=feed.log_bp(ratio), mean_bp=feed.log_bp(ratio, months),
        left=_leg(first.left, last.left, months), right=_leg(first.right, last.right, months),
    )


def window(series, first, last):
    """Вернуть сравнение заявленного календарного окна и его годовых строк"""
    feed.require(type(first) is type(last) is int and first <= last, "Годы запроса")
    selected = tuple(p for p in _calendar(series) if first <= p.year <= last)
    feed.require(
        selected and selected[0].year == first and selected[-1].year == last,
        "Год отсутствует в горизонте",
    )
    return dict(_report(selected), rows=[dict(year=p.year, **_report((p,))) for p in selected])


def _five_years(periods):
    windows = []
    for i in range(len(periods) - 4):
        cohort = periods[i:i + 5]
        if all(p.months == 12 for p in cohort):
            windows.append((cohort, feed.total(cohort)))

    n = len(windows)
    signs = [feed.sign(ratio) for _, ratio in windows]
    counts = dict(positive=signs.count(1), zero=signs.count(0), negative=signs.count(-1))

    def brief(item):
        subset, ratio = item
        return dict(first=subset[0].year, last=subset[-1].year, phase=_phase(subset),
                    ratio=feed.exact(ratio), bp=feed.log_bp(ratio))

    return dict(
        windows=n, phase=_phase(periods), **counts,
        shares={key: feed.exact(Fraction(count, n)) if n else None for key, count in counts.items()},
        # Равные отношения в хронологическом ряду оставляют самый ранний ключ
        worst=brief(min(windows, key=lambda x: x[1])) if n else None,
        best=brief(max(windows, key=lambda x: x[1])) if n else None,
    )


def study():
    cases, five_years = [], []
    for pair, horizon, series in feed.cases():
        cases.append(dict(pair=pair, horizon=horizon, result=window(series, series[0].year, series[-1].year)))
        five_years.append(dict(pair=pair, horizon=horizon, result=_five_years(series)))
    return dict(cases=cases, five_years=five_years)
