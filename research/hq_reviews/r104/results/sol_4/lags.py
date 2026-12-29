"""Давность последней допустимой цены по утвержденным агрегатам."""

from datetime import date
from fractions import Fraction

BINS = {"1": (1, 1), "2-5": (2, 5), "6-10": (6, 10), ">10": (11, None)}
COUNT_FIELDS = (
    "missing", "exit_missing", "next_missing", "no_later", "prior_gaps", "source_change", "lag_sum",
)


def _count(value):
    if not value.isascii() or not value.isdigit():
        raise ValueError(f"STOP некорректный архивный счетчик {value!r}")
    return int(value)


def read_lag_groups(rows):
    groups = {}
    for row in rows:
        key = row["exit"], row["lag_sessions"]
        exit_flag, band = key
        if key in groups or exit_flag not in ("0", "1") or band not in BINS:
            raise ValueError(f"STOP неизвестная или повторная группа давности {key}")
        counts = {field: _count(row[field]) for field in COUNT_FIELDS}
        number, lag_sum = counts["missing"], counts["lag_sum"]
        low, high = BINS[band]
        if (counts["exit_missing"] != number * int(exit_flag)
                or not counts["no_later"] <= counts["next_missing"] <= number
                or counts["source_change"] > number or lag_sum < low * number
                or (high is not None and lag_sum > high * number)
                or not number and any(counts.values())):
            raise ValueError(f"STOP несогласованные счетчики группы {key}")
        groups[key] = counts
    expected = {(flag, band) for flag in ("0", "1") for band in BINS}
    if groups.keys() != expected:
        raise ValueError("STOP неполное распределение давности")
    return groups


def _month_index(value):
    day = date.fromisoformat(value + "-01")
    return day.year * 12 + day.month - 1


def reconcile_months(rows, groups):
    totals = dict.fromkeys(("h60", *COUNT_FIELDS), 0)
    active_months = 0
    previous = _month_index("1996-12")
    for row in rows:
        index = _month_index(row["return_month"])
        signal_day = date.fromisoformat(row["signal"])
        if index != previous + 1 or _month_index(signal_day.isoformat()[:7]) + 1 != index:
            raise ValueError(f"STOP несогласованный месяц архива {row['return_month']}")
        previous = index
        values = {field: _count(row[field]) for field in totals}
        if (not values["exit_missing"] <= values["missing"] <= values["h60"]
                or not values["no_later"] <= values["next_missing"] <= values["missing"]
                or values["source_change"] > values["missing"]
                or values["lag_sum"] < values["missing"]):
            raise ValueError(f"STOP несогласованная месячная строка {row['return_month']}")
        active_months += values["missing"] > 0
        for field in totals:
            totals[field] += values[field]
    if previous != _month_index("2021-12"):
        raise ValueError("STOP неполная 25-летняя архивная ось")
    for field in COUNT_FIELDS:
        if totals[field] != sum(group[field] for group in groups.values()):
            raise ValueError(f"STOP месячные и сгруппированные данные расходятся по полю {field}")
    return {"missing_months": active_months, **totals}


def _ceil_divide(numerator, denominator):
    return -(-numerator // denominator)


def _order_bounds(bins, rank):
    """Целые границы порядковой статистики из числа наблюдений и суммы каждой группы."""
    for band, counts in bins.items():
        size, lag_sum = counts["missing"], counts["lag_sum"]
        if rank > size:
            rank -= size
            continue
        low, high = BINS[band]
        implied_high = lag_sum - (size - 1) * low
        high = implied_high if high is None else min(implied_high, high)
        lower = max(low, _ceil_divide(lag_sum - (size - rank) * high, rank))
        upper = min(high, (lag_sum - (rank - 1) * low) // (size - rank + 1))
        return band, lower, upper
    raise ValueError("STOP ранг медианы вне распределения")


def lag_statistics(groups):
    cover, lags = [], []
    selected = {}
    for state, flags in (
        ("ALL", ("0", "1")), ("MEMBERSHIP_ENDED", ("1",)), ("MEMBERSHIP_CONTINUES", ("0",)),
    ):
        bins = {
            band: {field: sum(groups[flag, band][field] for flag in flags) for field in COUNT_FIELDS}
            for band in BINS
        }
        selected[state] = bins
        total = sum(bucket["missing"] for bucket in bins.values())
        lag_sum = sum(bucket["lag_sum"] for bucket in bins.values())
        cutoffs = ((1, ("1",)), (5, ("1", "2-5")), (10, ("1", "2-5", "6-10")))
        for max_age, eligible in cutoffs:
            covered = sum(bins[band]["missing"] for band in eligible)
            cover.append({
                "membership": state, "max_lag_sessions": max_age, "end_prices_missing": total,
                "with_last_mark_no_older_than_limit": covered, "outside_limit": total - covered,
                "share_within_limit_exact": str(Fraction(covered, total)) if total else None,
                "market_execution_status": "UNKNOWN",
            })
        median_low = median_high = None
        median_groups = None
        if total:
            first = _order_bounds(bins, (total + 1) // 2)
            second = _order_bounds(bins, (total + 2) // 2)
            median_low = str(Fraction(first[1] + second[1], 2))
            median_high = str(Fraction(first[2] + second[2], 2))
            median_groups = first[0] if first[0] == second[0] else f"{first[0]}|{second[0]}"
        lags.append({
            "membership": state, "end_prices_missing": total, "lag_sum_sessions": lag_sum,
            "mean_lag_sessions_exact": str(Fraction(lag_sum, total)) if total else None,
            "median_lag_group": median_groups, "median_lower_sessions": median_low,
            "median_upper_sessions": median_high,
            "next_price_missing": sum(bucket["next_missing"] for bucket in bins.values()),
            "no_mark_after_signal": sum(bucket["no_later"] for bucket in bins.values()),
            "prior_gaps": sum(bucket["prior_gaps"] for bucket in bins.values()),
            "source_changes": sum(bucket["source_change"] for bucket in bins.values()),
        })
    return cover, lags, selected


def median_tail_examples(bins_by_membership):
    """Два совместимых распределения хвоста, когда обе медианы лежат в нем."""
    overall = bins_by_membership["ALL"]
    ended = bins_by_membership["MEMBERSHIP_ENDED"]
    if overall[">10"] != ended[">10"]:
        return []
    size, lag_sum = overall[">10"]["missing"], overall[">10"]["lag_sum"]
    low = BINS[">10"][0]
    ranks = []
    for bins in (overall, ended):
        points = sum(bucket["missing"] for bucket in bins.values())
        preceding = points - size
        ranks.extend(((points + 1) // 2 - preceding, (points + 2) // 2 - preceding))
    if not ranks or min(ranks) < 1 or max(ranks) >= size:
        return []
    rows = []
    for name, head_count in (("LOWER_WITNESS", max(ranks)), ("UPPER_WITNESS", min(ranks) - 1)):
        rest = size - head_count
        average, rest_high = divmod(lag_sum - head_count * low, rest)
        counts = {}
        for age, count in ((low, head_count), (average, rest - rest_high), (average + 1, rest_high)):
            if count:
                counts[age] = counts.get(age, 0) + count
        rows.append({
            "example": name,
            "tail_sessions_and_counts": [{"age_sessions": age, "count": count} for age, count in sorted(counts.items())],
        })
    return rows
