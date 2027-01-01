"""Разложение разности логарифмического роста вокруг июня 2019"""

from datetime import date
from fractions import Fraction

from r178 import feed


def _check_path(series, calendar, previous=None):
    for period, (year, month, months, phase) in zip(series, calendar, strict=True):
        feed.require(isinstance(period, feed.Period), "Строка пары")
        left, right = period.left, period.right
        feed.require(isinstance(left, feed.Leg) and isinstance(right, feed.Leg), "Книги пары")
        feed.require(
            f"{left.book}-{right.book}" in feed.PAIRS
            and isinstance(left.end, str) and left.end == right.end,
            "Ключ пары",
        )
        end = date.fromisoformat(left.end)
        feed.require(end.isoformat() == left.end and (end.year, end.month) == (year, month), "Календарь")

        prior_legs = (previous.left, previous.right) if previous is not None else (None, None)
        for leg, prior in zip((left, right), prior_legs, strict=True):
            feed.require(
                type(leg.months) is int and leg.months == months and leg.phase == phase
                and type(leg.substitutions) is int and leg.substitutions >= 0
                and (phase == "FLAT" or leg.substitutions == 0),
                "Месяцы, подстановки или статус",
            )
            feed.require(
                all(isinstance(value, Fraction) and value > 0 for value in (leg.opening, leg.closing)),
                "Оценка счета",
            )
            if prior is None:
                feed.require(leg.start == "1996-12-31", "Исходная дата")
            else:
                feed.require(
                    (leg.book, leg.start, leg.opening) == (prior.book, prior.end, prior.closing),
                    "Разрыв переноса капитала",
                )
        previous = period


def _part(start, end, months, ratio, left_substitutions, right_substitutions, phase):
    return dict(
        start=start, end=end, months=months, ratio=feed.exact(ratio), bp=feed.log_bp(ratio),
        left_substitutions=left_substitutions, right_substitutions=right_substitutions, phase=phase,
    )


def _complete_part(series):
    return _part(
        series[0].left.start, series[-1].left.end, sum(period.months for period in series),
        feed.total(series),
        sum(p.left.substitutions for p in series), sum(p.right.substitutions for p in series),
        series[-1].left.phase,
    )


def bridge(short, main, flat):
    """Связать 264, 270 и 300 месяцев одного контраста по граничным оценкам"""
    feed.require(
        all(isinstance(series, tuple) and len(series) == length
            for series, length in zip((short, main, flat), (22, 23, 25), strict=True))
        and short == main[:-1] == flat[:22],
        "Общие 264 месяца",
    )
    _check_path(
        flat,
        ((year, 12, 12, "STRICT" if year <= 2018 else "FLAT") for year in feed.YEARS),
    )
    june = main[-1]
    _check_path((june,), ((2019, 6, 6, "STRICT"),), previous=short[-1])
    feed.require(june.left.end == "2019-06-28" and flat[-1].left.end == "2021-12-31", "Граница горизонта")

    year_2019, year_2020, year_2021 = flat[22:]
    late_2019 = (
        (year_2019.left.closing / june.left.closing)
        / (year_2019.right.closing / june.right.closing)
    )
    suffix = late_2019 * year_2020.ratio * year_2021.ratio
    observed, extended = feed.total(main), feed.total(flat)
    feed.require(observed * suffix == extended, "Стык отношений 270 и 300 месяцев")

    parts = [
        _complete_part(short),
        _complete_part((june,)),
        _part(
            june.left.end, year_2019.left.end, 6, late_2019,
            year_2019.left.substitutions - june.left.substitutions,
            year_2019.right.substitutions - june.right.substitutions,
            year_2019.left.phase,
        ),
        _complete_part((year_2020,)),
        _complete_part((year_2021,)),
    ]
    return dict(
        observed=feed.exact(observed), suffix=feed.exact(suffix), tie=feed.exact(1 / observed),
        extended=feed.exact(extended), parts=parts,
    )


def _effects(pair, result):
    observed, suffix, tie, extended = (
        Fraction(*result[key]) for key in ("observed", "suffix", "tie", "extended")
    )
    original = feed.sign(observed)
    final = feed.sign(extended)
    years = []
    for part in result["parts"][2:]:
        direction = feed.sign(Fraction(*part["ratio"]))
        if direction == 0:
            effect = "NEUTRAL"
        elif original == 0:
            effect = "NO_BASE"
        else:
            effect = "REINFORCES" if original == direction else "OFFSETS"
        years.append(dict(year=int(part["end"][:4]), sign=direction, effect=effect))
    return dict(
        pair=pair, sign_264=feed.sign(Fraction(*result["parts"][0]["ratio"])),
        sign_270=original, sign_300=final, reversed=original * final == -1,
        tie_relative_change=feed.exact(tie / suffix - 1),
        tie_log_bp=feed.log_bp(tie / suffix), conditional=years,
    )


def study():
    """Сравнить шесть опубликованных пар и выделить вклад продолжения"""
    cases, effects = [], []
    for pair in feed.PAIRS:
        result = bridge(*(feed.series(pair, n) for n in (264, 270, 300)))
        cases.append(dict(pair=pair, horizon=300, result=result))
        effects.append(_effects(pair, result))
    return dict(cases=cases, effects=effects)
