"""Сверка численностей и границ наблюдения по открытым счетчикам R119"""

import csv
from collections import Counter, defaultdict
from datetime import date
from fractions import Fraction

from api import HORIZONS, absence, count


YEARS = (25, 35, 40, 50)
POPULATIONS = ("train", "current", "common")
SCENARIOS = ("P", "Q")
GAP_PRICES = ("absent", "blank", "zero", "quote")
PRICE_CLASSES = (*GAP_PRICES, "positive")
RET_CODES = ("numeric", "blank", "letter", "special", "absent")
HISTORY_GROUPS = {
    "full": (("short", "9", "60"), 0, "strict", "quoted"),
    "p9": (("9", "60"), 9, "strict9", "quoted9"),
    "p60": (("60",), 60, "strict60", "quoted60"),
}
LAST_MONTH = 599
EPOCH = 1972


def _read(folder, name):
    with (folder / f"{name}.csv").open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def month_index(value):
    parsed = date.fromisoformat(f"{value}-01")
    if parsed.isoformat()[:7] != value or not EPOCH <= parsed.year <= 2021:
        raise ValueError(f"INVALID_MONTH: {value!r}")
    return (parsed.year - EPOCH) * 12 + parsed.month - 1


def month_label(index):
    year, month = divmod(index, 12)
    return f"{EPOCH + year:04d}-{month + 1:02d}"


def population_scope(years, population):
    planned = LAST_MONTH + 1 - years * 12
    first_current = max(60, planned)
    first_common = max(70, planned)
    if population == "train":
        return first_common - 61, LAST_MONTH - 2, ("9", "60")
    first = first_current if population == "current" else first_common
    return first, LAST_MONTH, ("60",)


def _monthly_counts(months, gaps):
    by_month = defaultdict(Counter)
    seen = set()
    for row in gaps:
        t = month_index(row["month"])
        band, price, ret, q = (row[k] for k in ("band", "end_price", "end_ret", "q"))
        key = t, band, price, ret, q
        if key in seen:
            raise ValueError(f"DUPLICATE_GAP_CELL: {key}")
        seen.add(key)
        if (
            band not in ("short", "9", "60") or price not in PRICE_CLASSES
            or ret not in RET_CODES or q not in ("0", "1")
            or (price == "absent") != (ret == "absent")
            or (q == "1" and (price not in ("positive", "quote") or ret != "numeric"))
        ):
            raise ValueError(f"INVALID_GAP_CELL: {key}")
        n = count(row["n"])
        if not n:
            raise ValueError(f"ZERO_GAP_CELL: {key}")
        by_month[t][band, price, ret, q] = n

    if len(months) != LAST_MONTH + 1:
        raise ValueError("INCOMPLETE_MONTH_CALENDAR")
    previous_end = None
    for t, row in enumerate(months):
        month = row["month"]
        signal, end = row["signal"], row["end"]
        if (
            month_index(month) != t or date.fromisoformat(end).isoformat()[:7] != month
            or date.fromisoformat(signal) >= date.fromisoformat(end)
            or (previous_end is not None and signal != previous_end)
        ):
            raise ValueError(f"MONTH_CALENDAR_MISMATCH: {month}")
        previous_end = end
        for group, (bands, threshold, strict, quoted) in HISTORY_GROUPS.items():
            strict_gaps = sum(n for (band, _, _, _), n in by_month[t].items() if band in bands)
            quoted_gaps = sum(n for (band, _, _, q), n in by_month[t].items()
                              if band in bands and q == "0")
            values = [row[field] for field in (group, strict, quoted)]
            if t < threshold:
                if values != ["UNKNOWN"] * 3 or strict_gaps:
                    raise ValueError(f"EARLY_HISTORY_MISMATCH: {month}/{group}")
            else:
                size, known_p, known_q = map(count, values)
                if (size - known_p, size - known_q) != (strict_gaps, quoted_gaps):
                    raise ValueError(f"MONTH_GAP_TOTAL_MISMATCH: {month}/{group}")
    return by_month


def _price_follow(rows):
    by_group = defaultdict(list)
    cells = set()
    for row in rows:
        if row["target"] != "price":
            continue
        years, h = count(row["years"]), count(row["horizon"])
        population, price, q = (row[k] for k in ("population", "end_price", "q"))
        if (
            years not in YEARS or population not in POPULATIONS or h not in HORIZONS
            or price not in PRICE_CLASSES or q not in ("0", "1")
        ):
            raise ValueError(f"INVALID_PRICE_FOLLOW_CELL: {row}")
        group = years, population, h, price, q
        cell = (*group, row["first"])
        if cell in cells:
            raise ValueError(f"DUPLICATE_PRICE_FOLLOW_CELL: {cell}")
        cells.add(cell)
        by_group[group].append(row)
    for (years, population, h, price, q), rows in by_group.items():
        if population in ("current", "common") and (
            population_scope(years, "current") == population_scope(years, "common")
        ):
            counterpart = "common" if population == "current" else "current"
            matched = by_group.get((years, counterpart, h, price, q), [])
            counts = {row["first"]: count(row["n"]) for row in rows}
            other = {row["first"]: count(row["n"]) for row in matched}
            if counts != other:
                raise ValueError(f"SAME_POPULATION_FOLLOW_MISMATCH: {years}/{h}/{price}/{q}")
    return by_group


def _share(numerator, denominator):
    return Fraction(numerator, denominator) if denominator else None


def calendar_outcomes(rows, starts, horizon, last=LAST_MONTH):
    """Отделяет поздние старты, включая наблюденные ранние возвраты"""
    if horizon not in HORIZONS:
        raise ValueError("INVALID_CALENDAR_HORIZON")
    result = absence(rows)
    if any(count(row["horizon"]) != horizon for row in rows):
        raise ValueError("FOLLOW_CALENDAR_HORIZON_MISMATCH")
    if any(index > last or n < 0 for index, n in starts.items()):
        raise ValueError("INVALID_STARTS")
    if result["total"] != sum(starts.values()):
        raise ValueError("FOLLOW_DENOMINATOR_MISMATCH")

    late = {last - t: n for t, n in starts.items() if t > last - horizon}
    late_total = sum(late.values())
    late_returned = late_total - result["censored"]
    first = Counter()
    for row in rows:
        if row["first"] not in ("NO", "CENSORED"):
            first[count(row["first"])] += count(row["n"])
    # Для поздней группы лаг j требует не менее j доступных закрытий
    max_late_returned = min(
        sum(n for lag, n in first.items() if lag < j)
        + sum(n for depth, n in late.items() if depth >= j)
        for j in range(1, horizon + 2)
    )
    if not 0 <= late_returned <= max_late_returned:
        raise ValueError("FOLLOW_LATE_OUTCOME_CONFLICT")

    full_total = result["total"] - late_total
    full_returned = result["returned"] - late_returned
    if full_returned + result["no"] != full_total:
        raise ValueError("FULL_WINDOW_BALANCE_MISMATCH")
    return dict(result, late_starts=late_total, late_returned=late_returned,
                full_total=full_total, full_returned=full_returned)


def _rate_row(stats):
    total = stats["total"]
    no = stats["no"]
    censored = stats["censored"]
    return dict(
        stats,
        not_observed_yet=no + censored,
        returned_share_all=_share(stats["returned"], total),
        no_share_all=_share(no, total),
        censored_share_all=_share(censored, total),
        not_observed_yet_share_all=_share(no + censored, total),
        eventual_no_lower_share=_share(no, total),
        eventual_no_upper_share=_share(no + censored, total),
        full_no=no,
        full_no_share=_share(no, stats["full_total"]),
        full_returned_share=_share(stats["full_returned"], stats["full_total"]),
        status="OK" if total else "NO_PAIRS",
    )


def _population_profile(by_month, first, last, bands):
    starts = defaultdict(Counter)
    reasons = Counter()
    for t in range(first, last + 1):
        for (band, price, ret, q), n in by_month[t].items():
            if band in bands:
                starts[price, q][t] += n
                reasons[price, ret, q] += n
    return starts, reasons


def _sum_counts(parts):
    fields = ("total", "returned", "no", "censored", "late_starts", "late_returned",
              "full_total", "full_returned")
    return {field: sum(row[field] for row in parts) for field in fields}


def _priority(rows, pool):
    order = sorted(GAP_PRICES, key=lambda price: (-rows[price]["no"], price))
    rank = {price: index for index, price in enumerate(order, 1) if rows[price]["no"]}
    checks = {
        "absent": "COVERAGE_THEN_EVENT_IDENTITY",
        "blank": "MISSING_PRICE_FIELD_THEN_EVENT",
        "zero": "PRICE_CODE_AND_UNIT",
        "quote": "QUOTE_BASIS_AND_TIME",
    }
    return [
        dict(price_class=price, confirmed_no=rows[price]["no"],
             share_of_confirmed_no_across_nonpositive=_share(rows[price]["no"], pool["no"]),
             eventual_no_class_share_lower=_share(
                 rows[price]["no"], pool["no"] + pool["censored"] - rows[price]["censored"]
             ),
             eventual_no_class_share_upper=_share(
                 rows[price]["no"] + rows[price]["censored"],
                 pool["no"] + rows[price]["censored"]
             ),
             full_no_share=rows[price]["full_no_share"],
             confirmed_no_rank=rank.get(price, ""),
             first_check=checks[price] if rows[price]["total"] else "NO_PAIRS")
        for price in order
    ]


def audit(folder):
    months = _read(folder, "months")
    by_month = _monthly_counts(months, _read(folder, "gaps"))
    follow = _price_follow(_read(folder, "follow"))
    rates, priority, reasons, calendars = [], [], [], []
    for years in YEARS:
        for population in POPULATIONS:
            first, last, bands = population_scope(years, population)
            starts, why = _population_profile(by_month, first, last, bands)
            calendars.append(dict(years=years, population=population, first_month=month_label(first),
                                  last_month=month_label(last), months=last - first + 1,
                                  bands="|".join(bands)))
            prefix = dict(years=years, population=population)
            for scenario in SCENARIOS:
                for price in PRICE_CLASSES:
                    for ret in RET_CODES:
                        strict = why[price, ret, "0"]
                        quoted = why[price, ret, "1"]
                        n = strict + quoted if scenario == "P" else strict
                        if n:
                            reasons.append(dict(**prefix, scenario=scenario, price_class=price,
                                                end_ret=ret, pairs=n))
            for h in HORIZONS:
                # Проверка мелких ячеек до объединения сценариев и классов
                pieces = {
                    (price, q): calendar_outcomes(
                        follow.get((years, population, h, price, q), []), starts[price, q], h
                    )
                    for price in PRICE_CLASSES for q in ("0", "1")
                }
                for scenario in SCENARIOS:
                    by_price = {
                        price: _sum_counts([pieces[price, "0"], pieces[price, "1"]])
                        if scenario == "P" else pieces[price, "0"]
                        for price in PRICE_CLASSES
                    }
                    pool = _sum_counts([by_price[price] for price in GAP_PRICES])
                    detailed = {price: _rate_row(stats) for price, stats in by_price.items()}
                    fields = dict(**prefix, scenario=scenario, horizon=h,
                                  latest_full_start=month_label(LAST_MONTH - h))
                    rates.extend(
                        dict(**fields, price_class=price,
                             observation="NEXT_MARK" if price == "positive" else "RETURN",
                             **row)
                        for price, row in {**detailed, "nonpositive": _rate_row(pool)}.items()
                    )
                    priority.extend(dict(**fields, **row) for row in _priority(detailed, pool))
    return rates, priority, reasons, calendars
