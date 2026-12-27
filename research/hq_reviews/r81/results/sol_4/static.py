"""Статическая выручка на одну акцию по подготовленным ценам и календарям R81."""

from collections import Counter, defaultdict
from datetime import date

from adapter import CalendarScope, calendar_index, sale_timeline


YEARS = ("2019", "2020", "2021")
OUTSIDE = "OUTSIDE"


def _usd(micro: int | None) -> str | None:
    if micro is None:
        return None
    dollars, remainder = divmod(micro, 1_000_000)
    return f"{dollars}.{remainder:06d}"


def _signal_by_day(scope: CalendarScope, schedule: list[dict]) -> dict[str, str]:
    trading = scope["trading"]
    signals = scope["signals"]
    year = scope["year"]
    horizon = 252
    if len(trading) != horizon + 1 or len(signals) != 12 or len(schedule) != len(signals):
        raise ValueError(f"Неполная сетка статического расчета {year}")
    schedule_by_signal = {row["signal"]: row for row in schedule}
    if set(schedule_by_signal) != set(signals):
        raise ValueError(f"Даты окон расходятся с календарем {year}")
    index = {day: number for number, day in enumerate(trading)}
    by_day = {}
    for slot, signal in enumerate(signals, start=1):
        end = signals[slot] if slot < len(signals) else trading[-1]
        window = trading[index[signal] + 1 : index[end] + 1]
        expected = (year, str(slot), window[0] if window else None, end)
        row = schedule_by_signal[signal]
        actual = (row["year"], row["slot"], row["next_session"], row["end"])
        if actual != expected or not window:
            raise ValueError(f"Расходятся границы окна {year}/{signal}")
        by_day.update(dict.fromkeys(window, signal))
    if tuple(by_day) != trading[1:]:
        raise ValueError(f"Окна не покрывают переходы старта {year}")
    return by_day


def _active_closes(year: str, closes: list[dict], signal_by_day: dict[str, str]) -> dict[str, list[dict]]:
    by_day: dict[str, list[dict]] = defaultdict(list)
    for row in closes:
        if not row["ordinal"]:
            continue
        day = row["date"]
        if row["year"] != year or signal_by_day.get(day) != row["signal"]:
            raise ValueError(f"Цена вне окна {year}/{day}/{row['security_id']}")
        by_day[day].append(row)
    ids_by_signal = {}
    for day, signal in signal_by_day.items():
        current = sorted(by_day[day], key=lambda row: int(row["ordinal"]))
        ids = tuple(row["security_id"] for row in current)
        if [row["ordinal"] for row in current] != [str(i) for i in range(1, 17)] or len(set(ids)) != 16 or "" in ids:
            raise ValueError(f"Неуникальные или неполные активные цены {year}/{day}")
        if ids_by_signal.setdefault(signal, ids) != ids:
            raise ValueError(f"Состав меняется внутри окна {year}/{signal}/{day}")
        by_day[day] = current
    return by_day


def _day_wait(scope: CalendarScope, day: str, naive_release: str) -> dict:
    timeline = sale_timeline(scope, day)
    release = timeline["release"]
    if release == naive_release:
        comparison = "SAME_RELEASE" if release != OUTSIDE else "OUTSIDE_BOTH"
    elif release == OUTSIDE:
        comparison = "ACTUAL_OUTSIDE"
    elif naive_release == OUTSIDE:
        comparison = "NAIVE_OUTSIDE"
    else:
        comparison = "LATER" if release > naive_release else "EARLIER"

    weekend = weekday = naive_days = delta = None
    if naive_release != OUTSIDE:
        naive_days = (date.fromisoformat(naive_release) - date.fromisoformat(day)).days
    if release != OUTSIDE:
        off_days = [row for key, row in scope["by_day"].items() if day < key <= release and row["trading"] == "0"]
        weekend = sum(date.fromisoformat(row["date"]).weekday() >= 5 for row in off_days)
        weekday = len(off_days) - weekend
        if naive_days is not None:
            assert timeline["elapsed_days"] is not None
            delta = timeline["elapsed_days"] - naive_days
    return {
        **timeline,
        "naive_third_trading_release": naive_release,
        "naive_elapsed_days": naive_days,
        "release_comparison": comparison,
        "days_later_than_naive": delta,
        "weekend_off_days": weekend,
        "weekday_off_days": weekday,
    }


def _one_share(row: dict, wait_days: int | None, lower_bound_days: int) -> dict:
    status = row["status"]
    cents = gross = fee = net = usd_days_micro = outside_usd_days_micro = None
    if status == "CONDITIONAL" and row["cents"].isdigit() and int(row["cents"]) > 0:
        cents = int(row["cents"])
        gross = 10_000 * cents
        fee = 3 * cents
        net = gross - fee
        if wait_days is None:
            outside_usd_days_micro = net * lower_bound_days
        else:
            usd_days_micro = net * wait_days
    elif status not in {"UNKNOWN", "STOP"} or row["cents"]:
        raise ValueError(f"Неверная цена или статус {row['year']}/{row['date']}/{row['security_id']}")
    return {
        "price_status": status, "price_reason": row["reason"], "close_cents": cents,
        "gross_micro": gross, "fee_micro": fee, "net_micro": net,
        "usd_days_micro": usd_days_micro, "usd_days": _usd(usd_days_micro),
        "outside_usd_days_lower_bound_micro": outside_usd_days_micro,
        "outside_usd_days_lower_bound": _usd(outside_usd_days_micro),
    }


def _year_summary(scope: CalendarScope, dates: list[dict], prices: list[dict], differences: list[dict]) -> dict:
    within = [row for row in dates if row["release"] != OUTSIDE]
    outside = [row for row in dates if row["release"] == OUTSIDE]
    priced = [row for row in prices if row["price_status"] == "CONDITIONAL"]
    known_inside = [row for row in priced if row["release"] != OUTSIDE]
    known_outside = [row for row in priced if row["release"] == OUTSIDE]
    exact_days = [row["usd_days_micro"] for row in known_inside]
    outside_days = [row["outside_usd_days_lower_bound_micro"] for row in known_outside]
    histogram = Counter((row["elapsed_sessions"], row["elapsed_days"]) for row in within)
    return {
        "start": scope["first_day"], "end": scope["last_day"],
        "transitions": len(dates), "active_keys": len(prices),
        "conditional_prices": len(priced), "unknown_prices": sum(row["price_status"] == "UNKNOWN" for row in prices),
        "stopped_prices": sum(row["price_status"] == "STOP" for row in prices),
        "release_in_start_dates": len(within), "release_outside_dates": len(outside),
        "release_in_start_keys": sum(row["release"] != OUTSIDE for row in prices),
        "release_outside_keys": sum(row["release"] == OUTSIDE for row in prices),
        "conditional_in_start_keys": len(known_inside), "conditional_outside_keys": len(known_outside),
        "outside_dates_with_settlement_inside": sum(row["settlement_date"] != OUTSIDE for row in outside),
        "min_known_wait_days": min((row["elapsed_days"] for row in within), default=None),
        "max_known_wait_days": max((row["elapsed_days"] for row in within), default=None),
        "min_known_wait_sessions": min((row["elapsed_sessions"] for row in within), default=None),
        "max_known_wait_sessions": max((row["elapsed_sessions"] for row in within), default=None),
        "dates_with_nontrading_gap": sum(row["elapsed_days"] > row["elapsed_sessions"] for row in within),
        "dates_with_weekend_gap": sum(row["weekend_off_days"] > 0 for row in within),
        "dates_with_weekday_gap": sum(row["weekday_off_days"] > 0 for row in within),
        "calendar_flag_difference_dates": len(differences),
        "release_vs_third_trading_different_dates": sum(row["release"] != row["naive_third_trading_release"] for row in dates),
        "release_comparison_counts": dict(sorted(Counter(row["release_comparison"] for row in dates).items())),
        "wait_histogram": [{"sessions": sessions, "days": days, "dates": count}
                           for (sessions, days), count in sorted(histogram.items())],
        "min_exact_usd_days_per_share": _usd(min(exact_days, default=None)),
        "max_exact_usd_days_per_share": _usd(max(exact_days, default=None)),
        "min_outside_usd_days_lower_bound_per_share": _usd(min(outside_days, default=None)),
        "max_outside_usd_days_lower_bound_per_share": _usd(max(outside_days, default=None)),
    }


def static_analysis(calendar_rows: list[dict], by_year: dict[str, list[dict]], schedule_rows: list[dict]) -> dict:
    calendars: dict[str, list[dict]] = defaultdict(list)
    schedules: dict[str, list[dict]] = defaultdict(list)
    for row in calendar_rows:
        calendars[row["year"]].append(row)
    for row in schedule_rows:
        schedules[row["year"]].append(row)
    if any(set(data) != set(YEARS) for data in (calendars, schedules, by_year)):
        raise ValueError("В статических входах должны быть три отдельных календарных старта")

    tables: dict[str, list[dict]] = {"settlement_dates.csv": [], "calendar_differences.csv": []}
    by_year_summary = {}
    witnesses = {}
    for year in YEARS:
        scope = calendar_index(year, calendars[year])
        signal_by_day = _signal_by_day(scope, schedules[year])
        active = _active_closes(year, by_year[year], signal_by_day)
        differences = [row for row in scope["by_day"].values() if row["trading"] != row["settlement"]]
        years_dates = []
        prices = []
        prepared_prices: dict[str, list[dict]] = {}
        trading = scope["trading"]
        for i, day in enumerate(trading[1:], start=1):
            naive_release = trading[i + 3] if i + 3 < len(trading) else OUTSIDE
            wait = _day_wait(scope, day, naive_release)
            identity = {"year": year, "signal": signal_by_day[day], "date": day}
            prepared_prices[day] = []
            for row in active[day]:
                # Поля T+2 общие для всех выпусков на одной торговой сессии.
                amounts = _one_share(row, wait["elapsed_days"], wait["lower_bound_days"])
                price = {**identity, "security_id": row["security_id"], "ordinal": int(row["ordinal"]),
                         **wait, **amounts}
                prices.append(price)
                if price["price_status"] == "CONDITIONAL":
                    prepared_prices[day].append(price)
            years_dates.append({**identity, **wait, "active_keys": len(active[day]),
                                "conditional_price_keys": len(prepared_prices[day])})

        relevant = {
            "weekend": [row for row in years_dates if row["release_comparison"] == "SAME_RELEASE" and row["weekend_off_days"]],
            "settlement_difference": [row for row in years_dates if row["release"] != row["naive_third_trading_release"]],
            "outside": [row for row in years_dates if row["release"] == OUTSIDE],
        }
        relevant["settlement_difference"].sort(key=lambda row: (-(row["days_later_than_naive"] or 0), row["date"]))
        witnesses[year] = {label: next((prepared_prices[row["date"]][0] for row in selected if prepared_prices[row["date"]]), None)
                           for label, selected in relevant.items()}
        tables["settlement_dates.csv"].extend(years_dates)
        tables["calendar_differences.csv"].extend(differences)
        tables[f"one_share_{year}.csv"] = prices
        by_year_summary[year] = _year_summary(scope, years_dates, prices, differences)

    return {"summary": {"by_year": by_year_summary, "witnesses": witnesses}, "rows": tables}
