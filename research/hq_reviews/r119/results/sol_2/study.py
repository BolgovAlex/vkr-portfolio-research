"""Границы повторного допуска из вложенных горизонтов наблюдения."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction

from api import END_PRICES, HISTORY, count_value, delay, earliest, observed_months, shift_month


YEARS = (25, 35, 40, 50)
POPULATIONS = {"train": "p9", "current": "p60", "common": "p60"}
HORIZONS = {"p9": (12, 60), "p60": (60, 120), "price": (1, 3, 12)}
CUTS = ("ALL", "NOT_POSITIVE", *END_PRICES)
COUNT_FIELDS = (
    "n", "yes", "no", "censored", "observed_sum", "hit_by_h_upper",
    "no_return_by_h_confirmed", "impossible_by_history_and_end",
    "at_history_min", "at_history_min_upper", "after_history_min", "after_history_min_upper",
    "at_end_specific_min", "at_end_specific_min_upper", "after_end_specific_min", "after_end_specific_min_upper",
    "censored_checked_short", "mean_lower_sum", "mean_upper_sum", "improve_short_sum", "improve_end_sum",
)


@dataclass(frozen=True)
class Window:
    horizon: int
    hits: Counter
    no: int
    censored: int
    observed_sum: int

    @property
    def yes(self):
        return self.hits.total()

    @property
    def n(self):
        return self.yes + self.no + self.censored


def as_window(rows, horizon):
    totals = delay(rows)
    hits = Counter()
    for row in rows:
        if row["first"] not in ("NO", "CENSORED"):
            hits[count_value(row["first"])] += count_value(row["n"])
    return Window(horizon, hits, totals["no"], totals["censored"], totals["observed_sum"])


def check_nesting(short, long):
    common_hits = Counter({j: count for j, count in long.hits.items() if j <= short.horizon})
    if (short.horizon >= long.horizon or short.n != long.n or short.hits != common_hits or
            short.censored > long.censored):
        raise ValueError(f"Несогласованные вложенные горизонты {short.horizon} и {long.horizon}")


def admission_counts(window, target, end_price, short=None):
    h = window.horizon
    threshold = earliest(target, end_price)
    k = HISTORY[target]
    if short is not None:
        check_nesting(short, window)
    old_censored = short.censored if short is not None else window.censored
    checked_censored = window.censored - old_censored
    checked_months = short.horizon if short is not None else 0
    buckets = ((old_censored, threshold), (checked_censored, max(threshold, checked_months + 1)))

    exact_at_k = window.hits[k]
    exact_at_floor = window.hits[threshold]
    minimum = window.observed_sum + h * window.no + sum(count * min(h, j) for count, j in buckets)
    maximum = window.observed_sum + h * (window.no + window.censored)
    return dict(
        n=window.n, yes=window.yes, no=window.no, censored=window.censored,
        observed_sum=window.observed_sum, hit_by_h_upper=window.yes + sum(count for count, j in buckets if j <= h),
        no_return_by_h_confirmed=window.no + sum(count for count, j in buckets if j > h),
        impossible_by_history_and_end=window.n if threshold > h else 0,
        at_history_min=exact_at_k, at_history_min_upper=exact_at_k + sum(count for count, j in buckets if j <= k <= h),
        after_history_min=window.yes - exact_at_k,
        after_history_min_upper=window.yes - exact_at_k + sum(count for count, j in buckets if max(j, k + 1) <= h),
        at_end_specific_min=exact_at_floor,
        at_end_specific_min_upper=exact_at_floor + sum(count for count, j in buckets if j <= threshold <= h),
        after_end_specific_min=window.yes - exact_at_floor,
        after_end_specific_min_upper=window.yes - exact_at_floor + sum(count for count, j in buckets if max(j, threshold + 1) <= h),
        censored_checked_short=checked_censored,
        mean_lower_sum=minimum, mean_upper_sum=maximum,
        improve_short_sum=checked_censored * (min(h, max(threshold, checked_months + 1)) - min(h, threshold)),
        improve_end_sum=old_censored * (min(h, threshold) - min(h, k)),
    )


def indexes(rows: list[dict[str, str]]):
    grouped = defaultdict(list)
    unique = set()
    for row in rows:
        years = count_value(row["years"])
        population, end_price, q = row["population"], row["end_price"], row["q"]
        target, h = row["target"], count_value(row["horizon"])
        if (years not in YEARS or population not in POPULATIONS or end_price not in END_PRICES or q not in ("0", "1")
                or target not in ("price", POPULATIONS.get(population)) or h not in HORIZONS.get(target, ())):
            raise ValueError(f"Частота вне контрактного среза: {row}")
        cell = (years, population, end_price, q, target, h)
        first = row["first"] if row["first"] in ("NO", "CENSORED") else count_value(row["first"])
        if (*cell, first) in unique:
            raise ValueError(f"Дубликат ячейки {(*cell, first)}")
        unique.add((*cell, first))
        grouped[cell].append(row)

    strata = {}
    for key in sorted({cell[:4] for cell in grouped}):
        target = POPULATIONS[key[1]]
        windows = {}
        for name in (target, "price"):
            present = []
            for h in HORIZONS[name]:
                cell = (*key, name, h)
                if cell not in grouped:
                    raise ValueError(f"Нет знаменателя частот для {cell}")
                windows[name, h] = as_window(grouped[cell], h)
                present.append(windows[name, h])
            for short, long in zip(present, present[1:]):
                check_nesting(short, long)
        if len({win.n for win in windows.values()}) != 1:
            raise ValueError(f"Разные размеры исходной группы: {key}")
        strata[key] = windows

    if {(year, pop) for year, pop, _, _ in strata} != {(year, pop) for year in YEARS for pop in POPULATIONS}:
        raise ValueError("Не все запланированные годы и группы присутствуют")
    return strata


def slices(aggregate, key, end_price, q, counts):
    ends = ("ALL", end_price) if end_price == "positive" else ("ALL", "NOT_POSITIVE", end_price)
    scenarios = ("P", "Q") if q == "0" else ("P",)
    for scenario in scenarios:
        for end in ends:
            aggregate[(*key, scenario, end)].update(counts)


def divide(a, n):
    return Fraction(a, n) if n else None


def admission_rows(rollup):
    rows = []
    for year in YEARS:
        for population, target in POPULATIONS.items():
            k = HISTORY[target]
            for h in HORIZONS[target]:
                for scenario in ("P", "Q"):
                    for end in CUTS:
                        counts = rollup[year, population, target, h, scenario, end]
                        n = counts["n"]
                        mean_lower = divide(counts["mean_lower_sum"], n)
                        mean_upper = divide(counts["mean_upper_sum"], n)
                        strict_hist = earliest(target, "absent" if end == "NOT_POSITIVE" else end) if end != "ALL" else ""
                        rows.append(dict(
                            years=year, population=population, scenario=scenario, end_price=end, target=target, horizon=h,
                            history_min_months=k, minimum_if_end_status_known=strict_hist,
                            delay_status="UNKNOWN" if not n else "EXACT" if mean_lower == mean_upper else "BOUNDED",
                            share_status="UNKNOWN" if not n else "EXACT" if counts["yes"] == counts["hit_by_h_upper"] else "BOUNDED",
                            **{name: counts[name] for name in COUNT_FIELDS},
                            hit_share_lower=divide(counts["yes"], n), hit_share_upper=divide(counts["hit_by_h_upper"], n),
                            censor_only_share_upper=divide(counts["yes"] + counts["censored"], n),
                            mean_lower=mean_lower, mean_upper=mean_upper,
                            extra_lower=mean_lower - k if mean_lower is not None else None,
                            extra_upper=mean_upper - k if mean_upper is not None else None,
                            gain_using_short=divide(counts["improve_short_sum"], n),
                            gain_using_end=divide(counts["improve_end_sum"], n),
                        ))
    return rows


def price_rows(rollup):
    rows = []
    for year in YEARS:
        for population in POPULATIONS:
            for h in HORIZONS["price"]:
                for scenario in ("P", "Q"):
                    for end in CUTS:
                        count = rollup[year, population, "price", h, scenario, end]
                        n, yes, censored = (count[name] for name in ("n", "yes", "censored"))
                        rows.append(dict(
                            years=year, population=population, scenario=scenario, end_price=end, horizon=h,
                            n=n, yes=yes, no=count["no"], censored=censored,
                            share_lower=divide(yes, n), share_upper=divide(yes + censored, n),
                        ))
    return rows


def calendar_rows(last_admission, last_price):
    result = []
    for target, horizons in HORIZONS.items():
        cutoff = last_price if target == "price" else last_admission
        for h in horizons:
            positive = earliest(target, "positive")
            not_positive = earliest(target, "absent")
            full = shift_month(cutoff, -h)
            if observed_months(full, cutoff) != h:
                raise ValueError("Несогласованная граница календаря")
            result.append(dict(
                target=target, horizon=h, last_observed_close=cutoff,
                min_positive_end=positive, min_nonpositive_end=not_positive,
                last_origin_positive=shift_month(cutoff, -positive) if positive <= h else "",
                last_origin_nonpositive=shift_month(cutoff, -not_positive) if not_positive <= h else "",
                last_origin_full_window=full,
            ))
    return result


def cohort_rows(first_calendar_month):
    result = []
    for year in YEARS:
        for population, target in POPULATIONS.items():
            first_decision = max(60 if population == "current" else 70, 600 - year * 12)
            first_origin = first_decision - 61 if population == "train" else first_decision
            last_origin = 597 if population == "train" else 599
            result.append(dict(
                years=year, population=population, target=target,
                first_decision=shift_month(first_calendar_month, first_decision),
                decision_months=600 - first_decision,
                first_origin=shift_month(first_calendar_month, first_origin),
                last_origin=shift_month(first_calendar_month, last_origin),
                origin_months=last_origin - first_origin + 1,
            ))
    return result


def analyze(rows, scope):
    last_admission, last_price = scope["last_admission_close"], scope["last_price_close"]
    if (scope["first"], scope["last"], scope["packages"], last_admission, last_price) != (
            "1972-01", "2021-12", 600, "2021-11", "2021-12"):
        raise ValueError("Календарь выходит за границы подготовленного R119")
    strata = indexes(rows)
    admission = defaultdict(Counter)
    prices = defaultdict(Counter)
    for (years, population, end_price, q), windows in strata.items():
        target = POPULATIONS[population]
        first, last = HORIZONS[target]
        for h in (first, last):
            counts = admission_counts(windows[target, h], target, end_price, short=windows[target, first] if h == last else None)
            slices(admission, (years, population, target, h), end_price, q, counts)
        for h in HORIZONS["price"]:
            w = windows["price", h]
            slices(prices, (years, population, "price", h), end_price, q,
                   dict(n=w.n, yes=w.yes, no=w.no, censored=w.censored))

    return dict(
        admission=admission_rows(admission),
        price_controls=price_rows(prices),
        calendar=calendar_rows(last_admission, last_price),
        cohorts=cohort_rows(scope["first"]),
    )
