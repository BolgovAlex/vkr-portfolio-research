"""Вес неизвестных исходов в равнодолевой раскладке R129 ALL"""

from collections import defaultdict
from decimal import Decimal, localcontext
from fractions import Fraction

from r183 import feed

CAPITAL = 100_000
EQUITY = 80_000
COUNTS = ("members", "exits", "unknown", "exit_unknown", "stay_unknown")
USD = ("unknown_usd", "exit_unknown_usd", "stay_unknown_usd", "known_usd")


def _show(value):
    if value is None:
        return None
    with localcontext() as context:
        context.prec = 60
        return f"{Decimal(value.numerator) / value.denominator:.6f}"


def _pct(numerator, denominator):
    return _show(100 * Fraction(numerator, denominator)) if denominator else None


def _amounts(counts):
    members = counts["members"]
    if not members:
        return dict.fromkeys(USD)
    return {
        **{
            key + "_usd": Fraction(EQUITY * counts[key], members)
            for key in ("unknown", "exit_unknown", "stay_unknown")
        },
        "known_usd": Fraction(EQUITY * (members - counts["unknown"]), members),
    }


def _exact_exposure(r):
    s, a = r["signal"], r["after"]
    members, exits = s["members"], a["exits"]
    unknown, exit_unknown, known = a["missing"], a["missing_exit"], a["known"]
    feed.require(
        all(type(n) is int and n >= 0 for n in (members, exits, unknown, exit_unknown, known)),
        "Число меток",
    )
    stay_unknown = unknown - exit_unknown
    feed.require(
        known + unknown == members and exit_unknown <= exits <= members
        and 0 <= stay_unknown <= members - exits,
        "Разложение исходов",
    )
    counts = dict(
        members=members, exits=exits, unknown=unknown,
        exit_unknown=exit_unknown, stay_unknown=stay_unknown,
    )
    return dict(
        **counts, **_amounts(counts),
        status="OK" if members else "UNKNOWN",
        reason=None if members else "NO_MEMBERS",
    )


def _display(row):
    return {key: _show(value) if key.endswith("_usd") else value for key, value in row.items()}


def exposure(r):
    """Показать веса всех меток сигнала, выход определен по исходу интервала"""
    return _display(_exact_exposure(r))


def _weight_view(money):
    return dict(
        _display(money),
        unknown_equity_pct=_pct(money["unknown_usd"], EQUITY) if money["unknown_usd"] is not None else None,
        exit_share_of_unknown_pct=_pct(money["exit_unknown_usd"], money["unknown_usd"]),
    )


def _summary(months):
    eligible = [row for row in months if row["members"]]
    with_gaps = [row for row in eligible if row["unknown"]]
    dominant = sum(2 * row["exit_unknown"] > row["unknown"] for row in with_gaps)
    counts = {key: sum(row[key] for row in eligible) for key in COUNTS}
    pooled = _amounts(counts)
    average = {
        key: sum(row[key] for row in eligible) / len(eligible) if eligible else None
        for key in USD
    }
    mean_gap = average["unknown_usd"] - pooled["unknown_usd"] if eligible else None
    return dict(
        months=len(months),
        months_with_denominator=len(eligible),
        months_without_denominator=len(months) - len(eligible),
        counts=counts,
        equal_months=_weight_view(average),
        weighted_by_rows=_weight_view(pooled),
        equal_minus_row_unknown_usd=_show(mean_gap),
        months_with_unknown=len(with_gaps),
        exit_majority_months=dominant,
        exit_majority_pct_of_months=_pct(dominant, len(eligible)),
        exit_majority_pct_of_unknown_months=_pct(dominant, len(with_gaps)),
        months_without_exits=sum(row["exits"] == 0 for row in eligible),
        months_without_stay_gaps=sum(row["stay_unknown"] == 0 for row in eligible),
        months_newly_clear_if_exits_resolved=sum(row["stay_unknown"] == 0 for row in with_gaps),
    ), average


def _extremes(rows, labels):
    valid = [row for row in rows if row["unknown_usd"] is not None]
    result = {}
    for key in USD[:-1]:
        if not valid:
            result[key] = dict(minimum=None, maximum=None)
        else:
            minimum = min(valid, key=lambda row: row[key])
            maximum = max(valid, key=lambda row: row[key])
            result[key] = {
                name: dict({label: row[label] for label in labels}, usd=_show(row[key]))
                for name, row in (("minimum", minimum), ("maximum", maximum))
            }
    return result


def study():
    """Разложить сводку по одному календарю индекса"""
    months = []
    by_year = defaultdict(list)
    for r in feed.cases():
        day, end = r["signal"]["day"], r["after"]["end"]
        row = dict(
            day=day, end=end, ready=r["signal"]["ready"], strict_out=r["after"]["strict_out"],
            **_exact_exposure(r),
        )
        months.append(row)
        by_year[int(end[:4])].append(row)

    cohorts = dict(
        ALL=months,
        READY=[row for row in months if row["ready"]],
        REFUSED=[row for row in months if not row["ready"]],
        STRICT_OUT=[row for row in months if row["strict_out"]],
    )
    scopes = {name: _summary(rows)[0] for name, rows in cohorts.items()}
    years, year_means = [], []
    for year, rows in sorted(by_year.items()):
        annual, mean = _summary(rows)
        years.append(dict(year=year, **annual))
        year_means.append(dict(year=year, **mean))

    return dict(
        version=feed.VERSION,
        capital_usd=_show(Fraction(CAPITAL)),
        equity_usd=_show(Fraction(EQUITY)),
        scopes=scopes,
        extremes=dict(
            months=_extremes(months, ("day", "end")),
            years=_extremes(year_means, ("year",)),
        ),
        years=years,
        rows=[_display(row) for row in months],
    )
