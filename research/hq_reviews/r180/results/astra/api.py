"""Ветви эффекта S01 на опубликованных парных интервалах M03 R2"""

from decimal import Decimal as D, localcontext
from fractions import Fraction as Q

from r180 import feed


BLOCKS = ("6", "3", "12")


def _decimal(q):
    return D(q.numerator) / q.denominator


def _bp(x):
    return feed.fmt(10000 * x)


def _annual_pct(x):
    return feed.fmt(100 * ((12 * x).exp() - 1))


def _verdict(mean, lower, upper, delta):
    """Проверка эффекта до обязательных ограничений риска и оборота"""
    feed.require(delta > 0 and lower <= upper, "Интервал или порог")
    if -delta < lower and upper < delta:
        return "EQUIVALENT"
    if mean >= delta and lower > 0:
        return "H_THRESHOLD"
    if mean <= -delta and upper < 0:
        return "CONTROL"
    return "UNDECIDED"


def _block(mean, bounds, delta):
    lower, upper = map(D, bounds["monthly_log_interval"])
    feed.require(lower.is_finite() and upper.is_finite(), "Границы")
    radius = max(abs(lower), abs(upper))
    return dict(
        lower_bp=_bp(lower),
        upper_bp=_bp(upper),
        radius_bp=_bp(radius),
        radius_monthly_exact=feed.exact(radius),
        radius_included=False,
        verdict=_verdict(mean, lower, upper, delta),
        equivalence_margin_bp=_bp(delta - radius),
        mean_minus_lower_bp=_bp(mean - lower),
        upper_minus_mean_bp=_bp(upper - mean),
        lower_annual_pct=_annual_pct(lower),
        upper_annual_pct=_annual_pct(upper),
        radius_annual_pct=_annual_pct(radius),
    )


def _segments(p):
    """Сверка записанных логарифмов с собственными множителями NAV"""
    s = p.stats
    rows = s["complete_post_execution_periods"]
    schedule = tuple((r["start_after_execution"], r["end_after_execution"]) for r in rows)
    first, last = s["first_scheduled_execution"], s["last_scheduled_execution"]
    feed.require(
        s["start"] == p.h.daily[0].date == p.m.daily[0].date
        and s["last"] == p.h.end.date == p.m.end.date
        and len(rows) == 24 and schedule == p.h.schedule == p.m.schedule
        and (first, last) == (schedule[0][0], schedule[-1][1])
        and all(a < b for a, b in schedule)
        and all(a[1] == b[0] for a, b in zip(schedule, schedule[1:])),
        "Границы полных периодов",
    )
    h, m = ({x.date: x.nav for x in book.daily} for book in (p.h, p.m))

    def check(start, end, recorded):
        ratio = (h[end] * m[start]) / (h[start] * m[end])
        feed.require(abs(_decimal(ratio).ln() - recorded) < D("1e-55"), "Связь с NAV")

    opening = D(s["initial_cash_to_first_execution_log_difference"])
    tail = D(s["last_execution_to_terminal_log_difference"])
    full = D(s["full_log_wealth_difference"])
    check(s["start"], first, opening)
    check(last, s["last"], tail)
    check(s["start"], s["last"], full)
    total = Q(0)
    for (a, b), row in zip(schedule, rows, strict=True):
        difference = D(row["candidate_minus_control_log"])
        check(a, b, difference)
        total += Q(difference)
    summed = _decimal(total)
    # Допуск относится только к сверке независимых записей, не к классификации
    feed.require(
        abs(summed - D(s["post_execution_period_log_difference_sum"])) < D("1e-55")
        and abs(opening + summed + tail - full) < D("1e-55"),
        "Состав полного роста",
    )
    return len(rows), opening, summed, tail, full


def effect(p) -> dict:
    """Средняя разность H минус M между исполнениями и отдельные края пути"""
    with localcontext() as ctx:
        ctx.prec = 70
        n, opening, total, tail, full = _segments(p)
        mean = total / n
        delta = D("1.005").ln() / 12
        inference = p.stats["monthly_inference"]
        intervals = inference["intervals_by_block_months"]
        feed.require(
            inference["primary_block_months"] == 6 and set(intervals) == set(BLOCKS)
            and inference["replicates_per_block"] == 10000 and inference["seed_per_block"] == 1729
            and abs(delta - inference["monthly_s01_practical_delta"]) < D("1e-16")
            and abs(mean - inference["monthly_log_effect"]) < D("1e-16"),
            "Публикация месячного эффекта",
        )
        return dict(
            intervals=n,
            monthly_bp=_bp(mean),
            delta_bp=_bp(delta),
            h_margin_bp=_bp(mean - delta),
            control_margin_bp=_bp(-delta - mean),
            annual_relative_pct=_annual_pct(mean),
            opening_bp=_bp(opening),
            periods_bp=_bp(total),
            tail_bp=_bp(tail),
            full_bp=_bp(full),
            blocks={k: _block(mean, intervals[k], delta) for k in BLOCKS},
        )


def study() -> dict:
    return {"cases": [dict(pair=p.key, result=effect(p)) for p in feed.cases()]}
