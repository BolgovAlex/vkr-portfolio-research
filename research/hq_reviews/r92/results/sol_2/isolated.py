"""Переоценка фиксированного probe отдельно в каждом окне"""

from collections import defaultdict
import csv
from importlib.util import module_from_spec, spec_from_file_location
import json

from driver import CENT_MICRO, START_NAV, calendar_grid, field, integer, require


YEARS = ("2019", "2021")
SPEC = "research/hq_reviews/r92"
CALENDAR = "research/hq_reviews/r82/shared/calendar.csv"


def load_inputs(root):
    calendars = {year: [] for year in YEARS}
    cases = {}
    with (root / CALENDAR).open(newline="", encoding="utf-8") as file:
        for row in csv.DictReader(file):
            calendars[row["year"]].append(row)
    for year in YEARS:
        path = root / SPEC / f"shared/control_{year}.json"
        cases[year] = json.loads(path.read_text(encoding="utf-8"))
    return cases, calendars


def load_probe(root):
    spec = spec_from_file_location("_r92_sol2_probe", root / SPEC / "probe.py")
    probe = module_from_spec(spec)
    spec.loader.exec_module(probe)
    return probe.isolated_account


def maybe_price(mapping, code, scope):
    value = mapping.get(code)
    return None if value in (None, "", "UNKNOWN") else integer(value, f"{scope}/{code}", 1)


def changes(stock, prior, today, key):
    rows = []
    for code, qty in sorted(stock.items()):
        p0 = maybe_price(prior, code, f"{key}/previous")
        p1 = maybe_price(today, code, f"{key}/close")
        failed = (["previous"] if p0 is None else []) + (["close"] if p1 is None else [])
        move = None if failed else qty * (p1 - p0) * CENT_MICRO
        rows.append(dict(security_id=code, shares=qty, previous_cents=p0, close_cents=p1, price_move_micro=move,
                         status="UNKNOWN" if failed else "OK", reason="|".join(failed)))
    return rows


def totals(rows):
    missing = [row["security_id"] for row in rows if row["status"] != "OK"]
    known = sum(row["price_move_micro"] for row in rows if row["status"] == "OK")
    return dict(status="UNKNOWN" if missing else "OK", price_move_micro=None if missing else known,
                known_part_micro=known, missing="|".join(missing),
                cancellation_micro=None if missing else sum(abs(row["price_move_micro"]) for row in rows) - abs(known))


def at_close(case, when, signal):
    observation = case["sessions"].get(when)
    if observation is None:
        return {}
    key = f"sessions/{when}"
    require(field(observation, "signal", key) == signal, key, "День относится к другому окну")
    prices = observation.get("prices_cents")
    if prices is None:
        return {}
    require(isinstance(prices, dict), key, "Ожидается словарь цен")
    return prices


def telescope(stock, daily, endpoints, key):
    by_code = defaultdict(list)
    for row in daily:
        by_code[row["security_id"]].append(row["price_move_micro"])
    result = []
    for row in changes(stock, *endpoints, key=key):
        code = row["security_id"]
        parts = by_code[code]
        move = row["price_move_micro"]
        added = sum(parts) if all(value is not None for value in parts) else None
        residual = None if added is None or move is None else added - move
        require(residual in (None, 0), f"{key}/{code}", "Сумма дней не равна разности концов")
        result.append(dict(security_id=code, shares=stock[code], entry_cents=row["previous_cents"],
                           end_cents=row["close_cents"], daily_sum_micro=added, endpoints_micro=move,
                           residual_micro=residual, status="OK" if residual == 0 else "UNKNOWN"))
    return result


def measure(case, calendar, probe):
    year = case["year"]
    require(case["label"] == "SYNTHETIC", year, "Допустим только учебный вход")
    trading, schedule = calendar_grid(calendar, year)
    steps, by_security, endpoints, windows = [], [], [], []
    previous_active = []
    for signal, (opening, end) in schedule.items():
        key = f"{year}/{signal}"
        month = field(case["signals"], signal, "signals")
        require((month["next_session"], month["end"]) == (opening, end), key, "Границы окна расходятся")
        signal_prices = month["marks_cents"]
        first_prices = {code: maybe_price(signal_prices, code, key) for code in previous_active}
        fixed_dates = trading[trading.index(opening):trading.index(end) + 1]
        dates = dict(year=year, signal=signal, first=opening, end=end)
        missing_baseline = [code for code, price in first_prices.items() if price is None]
        if missing_baseline:
            problem = "|".join(sorted(missing_baseline))
            for before, when in zip([signal, *fixed_dates[:-1]], fixed_dates, strict=True):
                steps.append(dict(year=year, signal=signal, date=when, previous_date=before,
                                  starting_nav_micro=START_NAV,
                                  status="UNKNOWN", price_move_micro=None, known_part_micro=None,
                                  missing=problem, cancellation_micro=None))
            windows.append(dict(dates, transitions=len(fixed_dates), starting_nav_micro=START_NAV,
                                daily_sum_micro=None, endpoints_micro=None, residual_micro=None,
                                missing=problem, status="UNKNOWN"))
            previous_active = month["active"]
            continue
        account = probe("H", signal, previous_active, signal_prices)
        stock = account["stock"]
        prior = signal_prices
        details, daily = [], []
        for before, when in zip([signal, *fixed_dates[:-1]], fixed_dates, strict=True):
            today = at_close(case, when, signal)
            rows = changes(stock, prior, today, f"{key}/{when}")
            slot = dict(year=year, signal=signal, date=when, previous_date=before)
            details.extend(dict(slot, **row) for row in rows)
            daily.append(dict(slot, starting_nav_micro=account["nav_micro"], **totals(rows)))
            prior = today
        checks = telescope(stock, details, (signal_prices, prior), key)
        steps.extend(daily)
        by_security.extend(details)
        endpoints.extend(dict(dates, **row) for row in checks)
        omissions = [row["security_id"] for row in checks if row["status"] == "UNKNOWN"]
        added = None
        if all(row["status"] == "OK" for row in daily):
            added = sum(row["price_move_micro"] for row in daily)
            require(added == sum(row["daily_sum_micro"] for row in checks), key, "Итоги дней и выпусков расходятся")
        direct = sum(row["endpoints_micro"] for row in checks) if all(
            row["endpoints_micro"] is not None for row in checks
        ) else None
        residual = None if added is None or direct is None else added - direct
        require(residual in (None, 0), key, "Итог окна расходится")
        windows.append(dict(dates, transitions=len(fixed_dates), starting_nav_micro=account["nav_micro"],
                            daily_sum_micro=added, endpoints_micro=direct, residual_micro=residual,
                            missing="|".join(omissions), status="OK" if residual == 0 else "UNKNOWN"))
        previous_active = month["active"]
    return dict(fixed_daily=steps, fixed_by_security=by_security, fixed_endpoints=endpoints, fixed_windows=windows)
