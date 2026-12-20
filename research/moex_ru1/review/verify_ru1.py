"""Независимый пересчет RU1 по исходным файлам и опубликованным таблицам"""

import argparse
import csv
import hashlib
import json
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from fractions import Fraction
from itertools import pairwise
from pathlib import Path

F = Fraction
PANEL_START = "2019-10-01"
PANEL_END = "2021-12-31"
FIELDS = ("LEGALCLOSEPRICE", "CLOSE")
ALLOCATION = {"base": (4, 5), "buffer": (40, 51)}
TICKERS = frozenset(
    [
        "AFKS",
        "AFLT",
        "ALRS",
        "CBOM",
        "CHMF",
        "DSKY",
        "FEES",
        "GAZP",
        "GMKN",
        "HYDR",
        "IRAO",
        "LKOH",
        "LSRG",
        "MAGN",
        "MGNT",
        "MOEX",
        "MTSS",
        "NLMK",
        "NVTK",
        "PHOR",
        "PIKK",
        "PLZL",
        "ROSN",
        "RTKM",
        "SBER",
        "SNGS",
        "TATN",
        "UPRO",
        "VTBR",
    ]
)
MONTHS = tuple(f"{year}-{month:02}" for year in (2020, 2021) for month in range(1, 13))
EVENT_PATH = "data/moex_event_cases/daily_main_board_observations.csv"


def demand(ok, details):
    if not ok:
        raise ValueError(details)


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        yield from csv.DictReader(stream)


def pinned(paths, manifest):
    demand(set(manifest) == set(paths), "не совпадает состав описи")
    for key, path in paths.items():
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024**2), b""):
                digest.update(chunk)
        demand(manifest[key] == {"bytes": path.stat().st_size, "sha256": digest.hexdigest()}, key)


def number(value):
    if not value:
        return None
    d = Decimal(value)
    return F(d) if d.is_finite() and d > 0 else None


def read_panel(path):
    dates, observations = set(), {}
    for record in rows(path):
        day = record["TRADEDATE"]
        if not PANEL_START <= day <= PANEL_END:
            continue
        if (record["BOARDID"], record["TRADINGSESSION"], record["CURRENCYID"]) != ("TQBR", "3", "SUR"):
            continue
        demand(date.fromisoformat(day).isoformat() == day, day)
        dates.add(day)
        ticker = record["SECID"]
        if ticker not in TICKERS:
            continue
        key = ticker, day
        demand(key not in observations, ("повтор", key))
        traded = all(number(record[column]) is not None for column in ("NUMTRADES", "VOLUME"))
        observations[key] = tuple(number(record[column]) if traded else None for column in ("VALUE", *FIELDS))
    return sorted(dates), observations


def identity(path, panel):
    identities = {}
    for record in rows(path):
        ticker = record["SECID"]
        if ticker not in TICKERS:
            continue
        isin, kind = record["ISIN"], record["TYPE"]
        demand(kind == "common_share" and isin.startswith("RU") and len(isin) == 12, ticker)
        demand(ticker not in identities and isin not in identities.values(), isin)
        identities[ticker] = isin
    december = {ticker for ticker, day in panel if day.startswith("2019-12")}
    demand(december == identities.keys() == TICKERS, "декабрьское покрытие справочника")


def csv_value(value):
    if value is None:
        return ""
    if isinstance(value, F):
        scaled = round(value * 10**9)
        sign = "-" if value < 0 else ""
        units, fraction = divmod(abs(scaled), 10**9)
        return f"{sign}{units}.{fraction:09d}"
    return str(value)


def compare(file, keys, expected):
    indexed = {}
    for row in rows(file):
        key = tuple(row[name] for name in keys)
        demand(key not in indexed, ("повтор результата", file.name, key))
        indexed[key] = row
    demand(indexed.keys() == expected.keys(), ("ключи результата", file.name))
    for key, fields in expected.items():
        actual = indexed[key]
        for field, value in fields.items():
            demand(
                actual[field] == csv_value(value), (file.name, key, field, actual[field], csv_value(value))
            )


def prices(panel, tickers, day, column):
    vector = tuple(panel.get((name, day), (None,) * 3)[column] for name in tickers)
    return vector if tickers and all(x is not None for x in vector) else None


def before_window(panel, dates):
    medians = []
    for ticker in TICKERS:
        turnover = [panel.get((ticker, day), (None,) * 3)[0] for day in dates]
        if None in turnover:
            return []
        values = sorted(turnover)
        medians.append((-(values[9] + values[10]), ticker))
    return [ticker for _, ticker in sorted(medians)[:10]]


def ratios_at(anchor, current):
    if anchor is None or current is None:
        return None
    return tuple(value / initial for value, initial in zip(current, anchor, strict=True))


def flags(ratios, mode):
    if ratios is None:
        return dict.fromkeys(("nav", "stock", "name", "total", "issue", "any"))
    equity_multiplier = sum(ratios)
    numerator, denominator = ALLOCATION[mode]
    stock = numerator * equity_multiplier
    largest = numerator * max(ratios)
    wealth = 10 * (denominator - numerator) + stock
    total_over = 5 * stock > 4 * wealth
    issue_over = 10 * largest > wealth
    return {
        "nav": wealth / (10 * denominator),
        "stock": stock / wealth,
        "name": largest / wealth,
        "total": int(total_over),
        "issue": int(issue_over),
        "any": int(total_over or issue_over),
    }


def day_rows(days, initial, quotes):
    result = []
    for day, previous, current in zip(days, [initial] + quotes, quotes):
        ratio, jump = ratios_at(initial, current), ratios_at(previous, current)
        row = {
            "status": "OK" if ratio else "UNKNOWN",
            "inside_10pct": None if ratio is None else int(all(9 <= 10 * x <= 11 for x in ratio)),
            "jump_gt25": None if jump is None else int(any(4 * x < 3 or 4 * x > 5 for x in jump)),
        }
        for mode in ALLOCATION:
            row.update({mode + "_" + field: value for field, value in flags(ratio, mode).items()})
        if ratio:
            demand(row["base_any"] >= row["buffer_any"], ("монотонность", day))
            demand(not (row["inside_10pct"] and row["buffer_any"]), ("стресс", day))
        result.append(row)
    return result


def summarize_window(result, mode):
    known = [r for r in result if r["status"] == "OK"]
    missing = len(result) - len(known)
    breached = [r for r in known if r[f"{mode}_any"]]
    return {
        "known_days": len(known),
        "missing_days": missing,
        "inside": sum(r["inside_10pct"] for r in known),
        "outside": sum(1 - r["inside_10pct"] for r in known),
        "outside_breach": sum(1 - r["inside_10pct"] for r in breached),
        "jumps": sum(r["jump_gt25"] == 1 for r in result),
        "first_breach": result[0][f"{mode}_any"],
        "last_breach": result[-1][f"{mode}_any"],
        "total_days": sum(r[f"{mode}_total"] for r in known),
        "issue_days": sum(r[f"{mode}_issue"] for r in known),
        "any_days": len(breached),
        "any_low": int(bool(breached)),
        "any_high": int(bool(breached or missing)),
        "peak_total_excess_bp": max(F(0), *(r[f"{mode}_stock"] * 10000 - 8000 for r in known))
        if known
        else None,
        "peak_issue_excess_bp": max(F(0), *(r[f"{mode}_name"] * 10000 - 1000 for r in known))
        if known
        else None,
        "end_factor": result[-1][f"{mode}_nav"],
    }


def mean(values):
    return sum(values) / len(values) if values else None


def roll_up(months, windows, field, mode):
    shared = {
        month
        for month in months
        if not any(windows[(month, col, policy)]["missing_days"] for col in FIELDS for policy in ALLOCATION)
    }
    complete = [windows[(month, field, mode)] for month in months if month in shared]
    all_windows = [windows[(month, field, mode)] for month in months]
    result = {
        "windows": len(months),
        "common": len(complete),
        "any_low": sum(x["any_low"] for x in all_windows),
        "any_high": sum(x["any_high"] for x in all_windows),
        "unknown_days": sum(x["missing_days"] for x in all_windows),
    }
    for target, source in (
        ("common_days", "known_days"),
        ("first", "first_breach"),
        ("last", "last_breach"),
        ("any_months", "any_low"),
        ("any_days", "any_days"),
        ("total_days", "total_days"),
        ("issue_days", "issue_days"),
        ("inside", "inside"),
        ("outside", "outside"),
        ("outside_breach", "outside_breach"),
    ):
        result[target] = sum(x[source] for x in complete)
    for target, source in (
        ("total_months", "total_days"),
        ("issue_months", "issue_days"),
        ("jump_windows", "jumps"),
    ):
        result[target] = sum(x[source] > 0 for x in complete)
    for key in ("peak_total_excess_bp", "peak_issue_excess_bp"):
        result[key] = max((x[key] for x in complete), default=None)
    result["inside_breach"] = result["any_days"] - result["outside_breach"]
    result["mean_end_change_bp"] = mean([10000 * (x["end_factor"] - 1) for x in complete])
    deltas = [
        10000 * (windows[(m, field, "buffer")]["end_factor"] - windows[(m, field, "base")]["end_factor"])
        for m in months
        if m in shared
    ]
    rising = [x for x in deltas if x < 0]
    falling = [x for x in deltas if x > 0]
    result.update(
        buffer_minus_base_bp=mean(deltas),
        rising=len(rising),
        falling=len(falling),
        mean_delta_rising_bp=mean(rising),
        mean_delta_falling_bp=mean(falling),
    )
    return result


def events(path):
    groups = defaultdict(dict)
    for r in rows(path):
        day = r["date"]
        if not "1900-01-01" <= day <= PANEL_END:
            continue
        group = groups[r["series_id"]]
        demand(day not in group and r["has_observed_trade_price"] in {"True", "False"}, day)
        group[day] = r["ticker"], r["board"], r["has_observed_trade_price"] == "True"
    demand(set(groups) == {"TNBP_RNHS", "URKA", "YUKO"}, "события")
    controls = {}
    for key, group in groups.items():
        known = [day for day, (_, _, observed) in group.items() if observed]
        dates = sorted(group)
        changes = [[b for a, b in pairwise(dates) if group[a][i] != group[b][i]] for i in (0, 1)]
        if key == "TNBP_RNHS":
            demand(
                changes[0] == ["2013-10-28"]
                and (group[dates[0]][0], group[dates[-1]][0]) == ("TNBP", "RNHS"),
                key,
            )
        controls[(key,)] = {
            "rows": len(dates),
            "observed": len(known),
            "missing": len(dates) - len(known),
            "last_observed": max(known),
            "trailing_unknown": sum(day > max(known) for day in dates),
            "ticker_changes": "|".join(changes[0]),
            "board_changes": "|".join(changes[1]),
            "final_cash": "UNKNOWN",
        }
    return controls


def artificial():
    demand(flags([F(11, 10)] * 10, "buffer")["stock"] == F(4, 5), "80% на границе ±10%")
    vector = [F(11, 10)] + [F(9, 10)] * 9
    worst_name = flags(vector, "buffer")
    demand((F(1, 10) - worst_name["name"]) * worst_name["nav"] == F(19, 2550), "запас выпуска")
    demand(flags([F(1)] * 10, "base")["any"] == 0, "исходное равенство")
    missing = day_rows(["a", "b"], tuple([F(1)] * 10), [None, tuple(vector)])
    w = summarize_window(missing, "buffer")
    demand((w["known_days"], w["any_low"], w["any_high"], w["first_breach"]) == (1, 0, 1, None), w)
    demand(missing[1]["jump_gt25"] is None, "нет замещения цены через пропуск")
    days = list(range(20))
    panel = {(ticker, day): (F(1), None, None) for ticker in TICKERS for day in days}
    demand(before_window(panel, days) == sorted(TICKERS)[:10], "ничья по обороту")
    panel[("SBER", 4)] = (None, None, None)
    demand(before_window(panel, days) == [], "пропуск оборота даже вне первой десятки")
    demand(all(number(x) is None for x in ("", "0", "-1", "NaN", "inf")), "непригодное число")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input_dir", type=Path)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    options = parser.parse_args()
    outputs = options.repo / "research/moex_ru1"
    files = {name: options.input_dir / name for name in ("market_history.csv", "security_descriptions.csv")}
    files[EVENT_PATH] = options.repo / EVENT_PATH
    pinned(files, json.loads((outputs / "inputs.json").read_bytes()))
    artificial()
    dates, panel = read_panel(files["market_history.csv"])
    identity(files["security_descriptions.csv"], panel)
    grouped = defaultdict(list)
    for day in dates:
        grouped[day[:7]].append(day)
    schedule, daily, windows = {}, {}, {}
    selected = Counter()
    for month in MONTHS:
        sessions = grouped[month]
        old = [d for d in dates if d < sessions[0]]
        anchor, lookback = old[-1], old[-21:-1]
        demand(len(lookback) == 20 and anchor[:7] == max(k for k in grouped if k < month), month)
        basket = before_window(panel, lookback)
        selected.update(basket)
        schedule[(month,)] = {
            "lookback_start": lookback[0],
            "lookback_end": lookback[-1],
            "anchor": anchor,
            "first": sessions[0],
            "last": sessions[-1],
            "sessions": len(sessions),
            "status": "OK" if basket else "UNKNOWN",
            "ranked_names": "|".join(basket),
        }
        for column, field in enumerate(FIELDS, 1):
            initial = prices(panel, basket, anchor, column)
            quotes = [prices(panel, basket, day, column) for day in sessions]
            checks = day_rows(sessions, initial, quotes)
            daily.update({(month, field, day): check for day, check in zip(sessions, checks)})
            for mode in ALLOCATION:
                windows[(month, field, mode)] = summarize_window(checks, mode)
    coverage = {}
    for ticker in TICKERS:
        records = [values for (k, _), values in panel.items() if k == ticker]
        counts = [sum(x[i] is not None for x in records) for i in range(3)]
        coverage[(ticker,)] = {
            "expected": len(dates),
            "seen": len(records),
            "turnover_known": counts[0],
            "legal_known": counts[1],
            "close_known": counts[2],
            "different": sum(x[1] is not None and x[2] is not None and x[1] != x[2] for x in records),
            "selected": selected[ticker],
        }
    summary = {
        (field, period, mode): roll_up(
            [m for m in MONTHS if m.startswith(period) or period == "all"], windows, field, mode
        )
        for field in FIELDS
        for period in ("2020", "2021", "all")
        for mode in ALLOCATION
    }
    for name, keys, values in (
        ("coverage", ("ticker",), coverage),
        ("schedule", ("month",), schedule),
        ("daily", ("month", "field", "session"), daily),
        ("windows", ("month", "field", "mode"), windows),
        ("summary", ("field", "period", "mode"), summary),
        ("event_controls", ("series_id",), events(files[EVENT_PATH])),
    ):
        compare(outputs / (name + ".csv"), keys, values)
        print(name, len(values), "PASS")
    mismatches = [
        day
        for (month, field, day), values in daily.items()
        if field == FIELDS[0] and values["buffer_any"] != daily[(month, FIELDS[1], day)]["buffer_any"]
    ]
    demand(mismatches == ["2021-03-15"], mismatches)
    print("чувствительность к полю CLOSE", mismatches[0])
    for field in FIELDS:
        for mode in ALLOCATION:
            s = summary[(field, "all", mode)]
            print(field, mode, f"{s['any_months']}/{s['common']}", f"{s['any_days']}/{s['common_days']}")
    print("PASS 3 хеша, состав, все даты и обе границы")


if __name__ == "__main__":
    main()
